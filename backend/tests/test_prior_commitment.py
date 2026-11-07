"""Published commitment strategies as baselines, and the task-value spread (ADR 0019).

What the comparison leans on: both modes are off by default, neither loses a
task or drops work already under way, opportunism never drops urgent work and
never switches without clearing its margin, churn is counted, and the spread
moves task value without moving any other random stream.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import replace

import pytest
from cause import tasks as tasks_mod
from cause.bidding.commitment import (
    NO_COMMITMENT,
    OpportunismPolicy,
    PreemptPolicy,
    PreemptReauctionPolicy,
    ReauctionPolicy,
)
from cause.bidding.policy import BidContext, BidPolicy
from cause.config import AnomalyConfig, SimConfig
from cause.sim import (
    Simulation,
    build_commitment_policy,
    build_policy,
    load_neutral_centre,
    split_policy_spec,
)
from cause.types import DroneState, TaskStatus


def loaded(seed: int = 3) -> SimConfig:
    """The `anomaly` world: saturated, with spikes, so every mode has work to do."""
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


def assert_consistent(sim: Simulation) -> None:
    """Every live task is open or held by exactly the drone it names."""
    for task in sim.state.tasks.values():
        if task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
            assert sim.state.drones[task.assigned_drone_id].current_task_id == task.id


# -- defaults and wiring -----------------------------------------------------


def test_new_modes_are_off_by_default() -> None:
    assert NO_COMMITMENT.reauction is False
    assert NO_COMMITMENT.switch_margin is None
    assert PreemptPolicy().decide(None).reauction is False  # type: ignore[arg-type]


def test_specs_name_the_new_modes_and_the_margin_comes_from_config() -> None:
    assert split_policy_spec("urgency+reauction") == ("urgency", "hold", "reauction")
    assert split_policy_spec("nearest+opportunism") == ("nearest", "hold", "opportunism")
    config = replace(SimConfig(), commitment=replace(SimConfig().commitment, switch_margin=0.5))
    policy = build_commitment_policy("opportunism", config)
    assert isinstance(policy, OpportunismPolicy)
    assert policy.decide(None).switch_margin == 0.5  # type: ignore[arg-type]


def test_opportunism_refuses_comms() -> None:
    # The re-auction modes accept comms since ADR 0020 (test_comms.py).
    config = SimConfig(seed=1)
    config = replace(config, comms=replace(config.comms, enabled=True))
    with pytest.raises(ValueError, match="ADR 0020"):
        Simulation(config, commitment_policy=OpportunismPolicy())


@pytest.mark.parametrize(
    "policy", [ReauctionPolicy(), OpportunismPolicy(), PreemptReauctionPolicy()]
)
def test_new_modes_refuse_bundles(policy) -> None:
    config = SimConfig(seed=1)
    config = replace(config, auction=replace(config.auction, resolver="cbba"))
    with pytest.raises(ValueError, match="ADR 0019"):
        Simulation(config, commitment_policy=policy)


def test_preemption_counts_as_reallocation() -> None:
    config = loaded()
    sim = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=PreemptPolicy())
    sim.run(2000)
    assert sim.state.preemptions > 0
    assert sim.state.reallocations == sim.state.preemptions
    summary = summary_of(sim)
    assert summary["reallocations"] == sim.state.preemptions
    assert 0.0 < summary["wasted_distance_share"] < 1.0


# -- re-auction --------------------------------------------------------------


class ReauctionSpy(Simulation):
    """Checks that a re-auction only ever releases work not yet started."""

    def _step_reauction(self):
        started = {
            d.id: d.current_task_id
            for d in self.state.drones.values()
            if d.state == DroneState.INSPECTING
        }
        released = super()._step_reauction()
        for drone_id, task_id in started.items():
            assert self.state.drones[drone_id].current_task_id == task_id
        self.releases = getattr(self, "releases", 0) + len(released)
        return released


def test_reauction_reallocates_without_losing_work() -> None:
    config = loaded()
    sim = ReauctionSpy(config, policy=build_policy("urgency", config),
                       commitment_policy=ReauctionPolicy())
    for _ in range(1200):
        sim.tick()
        assert_consistent(sim)
    assert sim.state.reallocations > 0
    # Most releases hand the drone its own task back; only changes count.
    assert sim.state.reallocations < sim.releases
    assert all(d.state != DroneState.GROUNDED for d in sim.state.drones.values())


def test_reauction_completes_work_like_the_firm_fleet() -> None:
    """A sanity bound, not a hypothesis: churn must not wreck throughput."""
    config = loaded(seed=4)
    done = {}
    for name, policy in (("firm", None), ("reauction", ReauctionPolicy())):
        sim = Simulation(config, policy=build_policy("urgency", config), commitment_policy=policy)
        sim.run(1200)
        done[name] = summary_of(sim)["tasks_completed"]
    assert done["reauction"] > 0.8 * done["firm"]


# -- opportunism -------------------------------------------------------------


class SwitchSpy(Simulation):
    """Checks every switch as it happens."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.switches = 0

    def _abandon(self, drone, reason: str) -> None:
        if reason.startswith("switched"):
            task = self.state.tasks[drone.current_task_id]
            assert not self._is_urgent(task), "urgent work was dropped"
            assert task.status == TaskStatus.ASSIGNED, "work under way was dropped"
        super()._abandon(drone, reason)

    def _assign(self, award) -> None:
        if "switched" in award.components:
            assert award.components["switched"] > 0.0
            drone = self.state.drones[award.drone_id]
            task = self.state.tasks[award.task_id]
            path = self.planner.plan(drone.cell, task.cell)
            energy = self.safety.sortie_energy(path.cost, task.inspection_duration)
            assert drone.battery - energy > self.config.safety.return_to_base_battery
            self.switches += 1
        super()._assign(award)


def test_opportunism_switches_within_the_floor_and_never_drops_urgent_work() -> None:
    config = loaded()
    sim = SwitchSpy(config, policy=build_policy("urgency", config),
                    commitment_policy=OpportunismPolicy(0.2))
    for _ in range(2000):
        sim.tick()
        assert_consistent(sim)
    assert sim.switches > 0
    assert sim.state.reallocations == sim.switches


def test_a_wider_margin_switches_less() -> None:
    config = loaded()
    counts = []
    for margin in (0.1, 1.0):
        sim = Simulation(config, policy=build_policy("urgency", config),
                         commitment_policy=OpportunismPolicy(margin))
        sim.run(1500)
        counts.append(sim.state.reallocations)
    assert counts[0] > counts[1]


def test_new_modes_draw_no_randomness() -> None:
    config = loaded()
    streams = []
    for policy in (None, ReauctionPolicy(), OpportunismPolicy()):
        sim = Simulation(config, policy=build_policy("urgency", config), commitment_policy=policy)
        sim.run(1000)
        streams.append([(a.asset_id, a.tick, a.magnitude) for a in sim.state.anomalies])
    assert len(streams[0]) > 5
    assert streams[0] == streams[1] == streams[2]


# -- task-value spread -------------------------------------------------------


def spread(config: SimConfig, w: float) -> SimConfig:
    return replace(config, tasks=replace(config.tasks, threshold_spread=w))


def test_zero_spread_is_the_uniform_world() -> None:
    config = SimConfig(seed=2)
    a = Simulation(config, policy=build_policy("nearest", config))
    b = Simulation(spread(config, 0.0), policy=build_policy("nearest", config))
    assert all(x.generation_threshold is None for x in b.state.assets.values())
    a.run(800)
    b.run(800)
    assert summary_of(a) == summary_of(b)


def test_spread_draws_thresholds_in_range_from_its_own_stream() -> None:
    config = loaded()
    a = Simulation(config, policy=build_policy("nearest", config))
    b = Simulation(spread(config, 0.2), policy=build_policy("nearest", config))
    thresholds = [x.generation_threshold for x in b.state.assets.values()]
    centre = load_neutral_centre(0.35, 0.2)
    assert all(centre - 0.2 <= t <= centre + 0.2 for t in thresholds)
    assert max(thresholds) - min(thresholds) > 0.2
    # Load-neutral: the mean generation rate (~1/threshold) is the uniform world's.
    assert sum(1 / t for t in thresholds) / len(thresholds) == pytest.approx(1 / 0.35, rel=0.08)
    # Same world otherwise: assets, weather and the anomaly stream are untouched.
    assert [x.cell for x in a.state.assets.values()] == [x.cell for x in b.state.assets.values()]
    a.run(600)
    b.run(600)
    stream = [(r.asset_id, r.tick, r.magnitude) for r in a.state.anomalies]
    assert stream == [(r.asset_id, r.tick, r.magnitude) for r in b.state.anomalies]


@pytest.mark.parametrize("w", [0.05, 0.2, 0.3])
def test_load_neutral_centre_preserves_mean_rate(w: float) -> None:
    import math

    c = load_neutral_centre(0.35, w)
    assert c > 0.35
    assert math.log((c + w) / (c - w)) / (2 * w) == pytest.approx(1 / 0.35, rel=1e-9)


def test_spread_must_stay_below_the_threshold() -> None:
    with pytest.raises(ValueError, match="threshold_spread"):
        Simulation(spread(SimConfig(seed=1), 0.35))


def test_generation_honours_the_asset_threshold() -> None:
    sim = Simulation(SimConfig(seed=1))
    asset = next(iter(sim.state.assets.values()))
    asset.criticality, asset.uncertainty = 1.0, 0.30  # info value 0.30 < 0.35
    asset.generation_threshold = 0.25
    created = tasks_mod.generate_tasks(sim.state, sim.config.tasks)
    assert asset.id in {t.asset_id for t in created}


def test_preempt_reauction_does_both() -> None:
    config = loaded()
    sim = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=PreemptReauctionPolicy())
    for _ in range(1200):
        sim.tick()
        assert_consistent(sim)
    assert sim.state.preemptions > 0
    assert sim.state.reallocations > sim.state.preemptions


# -- lazy pricing (roadmap item 15) ------------------------------------------


class _PricedInFull:
    """The same scores without `route_monotone`, so every bid goes through A*."""

    def __init__(self, inner: BidPolicy) -> None:
        self.inner = inner
        self.name = inner.name

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        return self.inner.score(ctx)


@pytest.mark.parametrize(
    ("bid_name", "noise"), [("urgency", 0.0), ("fixed", 0.0), ("urgency", 0.3)]
)
def test_lazy_pricing_changes_nothing_under_reauction(bid_name: str, noise: float) -> None:
    """Re-auction is where lazy pricing saves the most, so check it there, end to end.

    Pricing every bid in full (`route_monotone` off) must end in the same world:
    every summary number, every award and the same planner answers.
    """
    config = loaded()
    config = replace(config, auction=replace(config.auction, bid_noise=noise))
    runs = []
    for lazy in (True, False):
        policy = build_policy(bid_name, config)
        if not lazy:
            policy = _PricedInFull(policy)
        sim = Simulation(config, policy=policy, commitment_policy=PreemptReauctionPolicy())
        awards: list = []
        for _ in range(400):
            sim.tick()
            awards.extend(sim.state.last_awards)
        runs.append((summary_of(sim), awards))
    assert runs[0] == runs[1]
    assert runs[0][1]  # the run awarded work, so the comparison means something


# -- bid noise (roadmap item 16) ---------------------------------------------


def test_bid_noise_is_off_by_default_and_lognormal_when_on() -> None:
    config = loaded()
    assert config.auction.bid_noise == 0.0
    assert Simulation(config)._noise("d-00", "task-00001") == 1.0

    noisy = Simulation(replace(config, auction=replace(config.auction, bid_noise=0.3)))
    logs = []
    for tick in range(200):
        noisy.state.tick = tick
        logs += [math.log(noisy._noise(f"d-{d:02d}", "task-00001")) for d in range(10)]
    assert abs(statistics.fmean(logs)) < 0.05
    assert 0.27 < statistics.stdev(logs) < 0.33
    # Same key, same draw: a rerun reproduces it, and nothing came from state.rng.
    assert noisy._noise("d-03", "task-00001") == noisy._noise("d-03", "task-00001")


def test_bid_noise_reproduces_and_changes_the_run() -> None:
    config = loaded()
    noisy = replace(config, auction=replace(config.auction, bid_noise=0.3))
    out = []
    for cfg in (noisy, noisy, config):
        sim = Simulation(cfg, policy=build_policy("urgency", cfg),
                         commitment_policy=PreemptReauctionPolicy())
        sim.run(400)
        out.append(summary_of(sim))
    assert out[0] == out[1]
    assert out[0] != out[2]
