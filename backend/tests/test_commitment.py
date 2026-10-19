"""Commitment policies (ADR 0011): reserve and preemption.

What the paper leans on: the default changes nothing, urgent work is never
refused or dropped, routine work is never lost, and preemption cannot send a
drone on a sortie the floor would refuse.
"""

from __future__ import annotations

import csv
from dataclasses import replace

import pytest
from cause import anomalies
from cause.bidding.commitment import (
    Commitment,
    CommitmentContext,
    CommitmentPolicy,
    EnergySwitchPolicy,
    NoCommitmentPolicy,
    PreemptPolicy,
    PreemptReservePolicy,
)
from cause.bidding.fixed import UrgencyBidPolicy
from cause.bidding.idle import FleetEnergy, HoldIdlePolicy
from cause.bidding.policy import BidContext, Observation, TaskView
from cause.config import AnomalyConfig, AssetConfig, SimConfig
from cause.metrics import MetricsLogger
from cause.sim import (
    Simulation,
    build_commitment_policy,
    build_policy,
    policy_label,
    split_policy_spec,
)
from cause.types import DroneState, TaskStatus


def loaded(seed: int = 3) -> SimConfig:
    """The `anomaly` world: saturated, with spikes. Preemption has work to do."""
    config = SimConfig(seed=seed)
    return replace(
        config,
        assets=replace(config.assets, count=110, uncertainty_rate_max=0.0040),
        anomalies=AnomalyConfig(rate=0.01),
    )


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


class SeamSkipped(Simulation):
    """The simulation without the commitment steps at all."""

    def _step_commitment(self) -> None:
        return

    def _step_preempt(self) -> None:
        return


class Fixed:
    name = "fixed_test"

    def __init__(self, commitment: Commitment) -> None:
        self.commitment = commitment

    def decide(self, ctx: CommitmentContext) -> Commitment:
        return self.commitment


# -- the default is today's behaviour ---------------------------------------


def test_no_commitment_is_the_default() -> None:
    assert isinstance(Simulation(SimConfig(seed=1)).commitment_policy, NoCommitmentPolicy)


def test_no_commitment_reproduces_the_simulation_without_the_seam() -> None:
    config = loaded()
    a = Simulation(config, policy=build_policy("nearest", config))
    b = SeamSkipped(config, policy=build_policy("nearest", config))
    a.run(1200)
    b.run(1200)
    assert a.metrics.rows == b.metrics.rows
    assert summary_of(a) == summary_of(b)
    assert summary_of(a)["preemptions"] == 0


def test_commitment_policies_draw_no_randomness() -> None:
    config = loaded()
    streams = []
    for policy in (NoCommitmentPolicy(), PreemptReservePolicy()):
        sim = Simulation(config, policy=build_policy("urgency", config),
                         commitment_policy=policy)
        sim.run(1000)
        streams.append([(a.asset_id, a.tick, a.magnitude) for a in sim.state.anomalies])
    assert len(streams[0]) > 5
    assert streams[0] == streams[1]


# -- preemption ------------------------------------------------------------


def test_preemption_happens_under_load_and_loses_no_task() -> None:
    config = loaded()
    sim = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=PreemptPolicy())
    for _ in range(2000):
        sim.tick()
        # Every live task is either open or held by exactly the drone it names.
        for task in sim.state.tasks.values():
            if task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                assert sim.state.drones[task.assigned_drone_id].current_task_id == task.id
    assert sim.state.preemptions > 0


class PreemptSpy(Simulation):
    """Checks every preemption as it happens."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.checked = 0

    def _abandon(self, drone, reason: str) -> None:
        if reason.startswith("preempted"):
            task = self.state.tasks[drone.current_task_id]
            assert not self._is_urgent(task), "urgent work was dropped"
        super()._abandon(drone, reason)

    def _assign(self, award) -> None:
        if award.components.get("preempted"):
            drone = self.state.drones[award.drone_id]
            task = self.state.tasks[award.task_id]
            path = self.planner.plan(drone.cell, task.cell)
            energy = self.safety.sortie_energy(path.cost, task.inspection_duration)
            # The same predicate a bid must pass, evaluated before the drone moves.
            assert drone.battery - energy > self.config.safety.return_to_base_battery
            self.checked += 1
        super()._assign(award)


def test_preemption_respects_the_floor_and_never_drops_urgent_work() -> None:
    config = loaded()
    sim = PreemptSpy(config, policy=build_policy("urgency", config),
                     commitment_policy=PreemptPolicy())
    sim.run(2500)
    assert sim.checked > 0
    assert all(d.state != DroneState.GROUNDED for d in sim.state.drones.values())


def test_preemption_speeds_up_anomaly_response() -> None:
    config = loaded(seed=5)
    results = {}
    for policy in (NoCommitmentPolicy(), PreemptPolicy()):
        sim = Simulation(config, policy=build_policy("urgency", config),
                         commitment_policy=policy)
        sim.run(3000)
        results[policy.name] = summary_of(sim)["weighted_anomaly_response_ticks"]
    assert results["preempt"] < results["none"]


def with_min_severity(config: SimConfig, threshold: float) -> SimConfig:
    return replace(config, commitment=replace(config.commitment,
                                              preempt_min_severity=threshold))


class SeveritySpy(Simulation):
    """Records the severity of the anomaly behind every preemption."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.severities: list[float] = []

    def _assign(self, award) -> None:
        if award.components.get("preempted"):
            task = self.state.tasks[award.task_id]
            self.severities.append(anomalies.open_severity(self.state, task.asset_id))
        super()._assign(award)


def test_preemption_threshold_only_preempts_for_severe_anomalies() -> None:
    threshold = 0.35
    config = with_min_severity(loaded(), threshold)
    sim = SeveritySpy(config, policy=build_policy("urgency", config),
                      commitment_policy=PreemptPolicy())
    sim.run(2500)
    assert sim.severities, "nothing preempted -- the test proves nothing"
    assert min(sim.severities) >= threshold
    # And the bar actually removed some: the same run unfiltered preempts more.
    unfiltered = SeveritySpy(loaded(), policy=build_policy("urgency", loaded()),
                             commitment_policy=PreemptPolicy())
    unfiltered.run(2500)
    assert min(unfiltered.severities) < threshold


def test_an_unreachable_threshold_is_exactly_no_preemption() -> None:
    # The sweep's far end must be the `urgency` baseline itself, not an
    # approximation of it, or the dose-response curve has no anchored zero.
    config = loaded()
    off = Simulation(config, policy=build_policy("urgency", config))
    capped = with_min_severity(config, 2.0)  # severity is at most 0.9 x 1.0
    never = Simulation(capped, policy=build_policy("urgency", capped),
                       commitment_policy=PreemptPolicy())
    off.run(1500)
    never.run(1500)
    assert never.state.preemptions == 0
    assert off.metrics.rows == never.metrics.rows
    assert summary_of(off) == summary_of(never)


def test_anomalies_csv_has_one_row_per_anomaly(tmp_path) -> None:
    config = loaded()
    sim = Simulation(config, policy=build_policy("urgency", config),
                     metrics=MetricsLogger(run_dir=tmp_path))
    sim.run(800)
    sim.metrics.finalise(sim.state, config, "urgency")
    rows = list(csv.DictReader((tmp_path / "anomalies.csv").open(encoding="utf-8")))
    assert len(rows) == len(sim.state.anomalies) > 0
    for row, record in zip(rows, sim.state.anomalies, strict=True):
        assert float(row["severity"]) == pytest.approx(anomalies.severity(record), abs=1e-6)
        if record.resolved_tick is None:
            assert row["response_ticks"] == ""
        else:
            assert int(row["response_ticks"]) == record.resolved_tick - record.tick


# -- reserve ---------------------------------------------------------------


def test_reserve_never_lets_routine_work_take_the_last_free_drone() -> None:
    config = loaded()
    sim = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=Fixed(Commitment(reserve=1, preempt=False)))
    binding = 0
    for _ in range(2000):
        free = sum(1 for d in sim.state.drones.values()
                   if d.state == DroneState.IDLE and d.current_task_id is None)
        sim.tick()
        if free > 1:
            continue
        assigned_now = [t for t in sim.state.tasks.values() if t.assigned_tick == sim.state.tick]
        assert all(sim._is_urgent(t) for t in assigned_now)
        binding += any(t.status == TaskStatus.OPEN and not sim._is_urgent(t)
                       for t in sim.state.tasks.values())
    assert binding > 0, "the reserve never bound -- the test proves nothing"


def test_energy_switch_holds_a_reserve_only_when_recharges_are_frequent() -> None:
    switch = EnergySwitchPolicy(recharges=3)
    fleet = FleetEnergy(mean_battery=70, min_battery=40, charging=1,
                        ticks_since_recall=10, drain_per_tick=0.1)

    def ctx(recharges: int) -> CommitmentContext:
        return CommitmentContext(tick=100, fleet=fleet, open_tasks=3, open_urgent=1,
                                 idle_drones=2, recharges_recent=recharges)

    assert switch.decide(ctx(0)) == Commitment(reserve=0, preempt=True)
    assert switch.decide(ctx(5)) == Commitment(reserve=1, preempt=True)


def test_energy_switch_engages_in_an_energy_scarce_world() -> None:
    config = replace(loaded(), drones=replace(SimConfig().drones, drain_move=0.08,
                                              charge_rate=0.3),
                     assets=AssetConfig())
    sim = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=EnergySwitchPolicy())
    reserved = 0
    for _ in range(3000):
        sim.tick()
        reserved += sim.commitment.reserve
    assert reserved > 0


# -- urgency bidding, naming ------------------------------------------------


def _ctx(info_value: float, path_cost: float) -> BidContext:
    obs = Observation(tick=1, self_id="d", self_pos=(0.0, 0.0, 0), self_battery=90,
                      self_trust=1.0, self_state=DroneState.IDLE, self_bundle_size=0,
                      home_base=(0, 0, 0))
    task = TaskView(task_id="t", cell=(5, 5, 0), info_value=info_value, priority=0,
                    requires_close_inspection=False, created_tick=0)
    return BidContext(observation=obs, task=task, path_cost=path_cost, path_length=10)


def test_urgency_is_nearest_on_routine_work_and_prices_only_excess_value() -> None:
    policy = UrgencyBidPolicy(threshold=0.35)
    routine, components = policy.score(_ctx(0.35, 60.0))
    assert components["urgency"] == 0.0
    assert routine == pytest.approx(-0.5)
    urgent, components = policy.score(_ctx(0.85, 60.0))
    assert components["urgency"] == pytest.approx(0.5)
    assert urgent > routine


def test_specs_carry_a_commitment_part() -> None:
    assert split_policy_spec("urgency+preempt") == ("urgency", "hold", "preempt")
    assert split_policy_spec("urgency+anticipate+energy_switch") == (
        "urgency", "anticipate", "energy_switch")
    config = SimConfig()
    label = policy_label(build_policy("urgency", config), HoldIdlePolicy(),
                         build_commitment_policy("preempt_reserve", config))
    assert label == "urgency+preempt_reserve"
    assert split_policy_spec(label) == ("urgency", "hold", "preempt_reserve")
    with pytest.raises(KeyError):
        split_policy_spec("urgency+hoard")


def test_commitment_policies_satisfy_the_protocol() -> None:
    for policy in (NoCommitmentPolicy(), PreemptPolicy(), PreemptReservePolicy(),
                   EnergySwitchPolicy(), Fixed(Commitment())):
        assert isinstance(policy, CommitmentPolicy)


def test_open_anomaly_marks_an_asset_urgent_until_inspected() -> None:
    sim = Simulation(loaded())
    sim.run(400)
    assert sim.state.anomalies
    record = sim.state.anomalies[0]
    expected = any(r.asset_id == record.asset_id and r.resolved_tick is None
                   for r in sim.state.anomalies)
    assert anomalies.is_open(sim.state, record.asset_id) == expected
