"""Idle behaviour (ADR 0009): the IdlePolicy seam and the options it chooses.

The guarantees that matter are the ones the paper leans on: HOLD changes nothing
about any recorded result, repositioning never blocks real work, and the safety
check runs before the policy is asked.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from cause import drone as drone_mod
from cause.bidding.idle import (
    AnticipateIdlePolicy,
    HoldIdlePolicy,
    IdleAction,
    IdleContext,
    IdlePolicy,
)
from cause.config import AnomalyConfig, DroneConfig, SimConfig
from cause.metrics import WARMUP_TICKS
from cause.sim import Simulation, build_policy, policy_label, split_policy_spec
from cause.types import Drone, DroneState


def energy_scarce(seed: int = 5) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(config, drones=replace(config.drones, drain_move=0.08, charge_rate=0.3))


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


class SeamSkipped(Simulation):
    """The simulation as it was before ADR 0009: no idle step at all."""

    def _step_idle(self) -> None:
        return


class Spy:
    """An idle policy that records what it was asked, then anticipates."""

    name = "spy"

    def __init__(self) -> None:
        self.asked: list[IdleContext] = []

    def decide(self, ctx: IdleContext) -> IdleAction:
        self.asked.append(ctx)
        return IdleAction.ANTICIPATE


# -- HOLD is today's behaviour, exactly ------------------------------------


def test_hold_is_the_default() -> None:
    assert isinstance(Simulation(SimConfig(seed=1)).idle_policy, HoldIdlePolicy)


@pytest.mark.parametrize("config", [SimConfig(seed=4), energy_scarce(seed=4)])
def test_hold_reproduces_the_simulation_without_the_seam(config: SimConfig) -> None:
    """Every result recorded before ADR 0009 stays valid: HOLD is a true no-op."""
    held = Simulation(config, idle_policy=HoldIdlePolicy())
    skipped = SeamSkipped(config)
    held.run(1500)
    skipped.run(1500)

    assert held.metrics.rows == skipped.metrics.rows
    assert summary_of(held) == summary_of(skipped)
    assert summary_of(held)["total_reposition_distance"] == 0.0


def test_idle_policies_draw_no_randomness() -> None:
    """Same world for every idle policy: anomalies arrive identically (ADR 0007)."""
    config = replace(SimConfig(seed=7), anomalies=AnomalyConfig(rate=0.02))
    streams = []
    for idle in (HoldIdlePolicy(), AnticipateIdlePolicy()):
        sim = Simulation(config, idle_policy=idle)
        sim.run(1000)
        streams.append([(a.asset_id, a.tick, a.magnitude) for a in sim.state.anomalies])
    assert len(streams[0]) > 5
    assert streams[0] == streams[1]


# -- ANTICIPATE ------------------------------------------------------------


def test_anticipate_repositions_and_pays_for_it() -> None:
    hold = Simulation(SimConfig(seed=2), idle_policy=HoldIdlePolicy())
    anticipate = Simulation(SimConfig(seed=2), idle_policy=AnticipateIdlePolicy())
    hold.run(1200)
    anticipate.run(1200)

    assert summary_of(anticipate)["total_reposition_distance"] > 100
    # Flying to wait costs flying energy, not idle energy.
    assert summary_of(anticipate)["total_energy"] > summary_of(hold)["total_energy"]


def test_repositioning_drones_stay_biddable() -> None:
    """A drone mid-reposition must be able to win a task: waiting never blocks work."""
    sim = Simulation(SimConfig(seed=3), idle_policy=AnticipateIdlePolicy())
    won_mid_flight = 0
    for _ in range(1500):
        staging = {d.id for d in sim.state.drones.values() if drone_mod.is_repositioning(d)}
        sim.tick()
        won_mid_flight += sum(
            1
            for award in sim.state.last_awards
            if award.drone_id in staging
        )
    assert won_mid_flight > 0


def test_no_two_drones_stage_at_the_same_asset() -> None:
    sim = Simulation(SimConfig(seed=3), idle_policy=AnticipateIdlePolicy())
    for _ in range(1500):
        sim.tick()
        targets = [d.staging for d in sim.state.drones.values() if d.staging is not None]
        assert len(targets) == len(set(targets))


def test_repositioning_drone_drains_at_flight_rate() -> None:
    config = DroneConfig()
    drone = Drone(id="d", pos=(0.0, 0.0, 0), home_base=(0, 0, 0), state=DroneState.IDLE)
    assert drone_mod.drain_rate(drone, config) == config.drain_idle
    drone_mod.start_reposition(drone, (5, 0, 0), [(1, 0, 0), (5, 0, 0)])
    assert drone_mod.drain_rate(drone, config) == config.drain_move
    drone_mod.stop_reposition(drone)
    assert drone_mod.drain_rate(drone, config) == config.drain_idle
    assert drone.path == []


# -- the floor comes first -------------------------------------------------


def test_policy_is_never_asked_below_the_reposition_margin() -> None:
    config = energy_scarce()
    floor = config.safety.return_to_base_battery + config.safety.reposition_margin
    spy = Spy()
    sim = Simulation(config, idle_policy=spy)
    sim.run(3000)

    assert spy.asked
    assert all(ctx.observation.self_battery > floor for ctx in spy.asked)
    # The run must actually have gone below the margin, or this proves nothing.
    assert min(row["min_battery"] for row in sim.metrics.rows) < floor


def test_no_drone_repositions_below_the_margin() -> None:
    config = energy_scarce()
    floor = config.safety.return_to_base_battery + config.safety.reposition_margin
    sim = Simulation(config, idle_policy=AnticipateIdlePolicy())
    for _ in range(3000):
        sim.tick()
        for drone in sim.state.drones.values():
            if drone_mod.is_repositioning(drone):
                # Checked at step 4b; at most one tick of flight drain since.
                assert drone.battery > floor - config.drones.drain_move * config.dt


def test_the_fleet_energy_context_is_populated() -> None:
    spy = Spy()
    sim = Simulation(energy_scarce(), idle_policy=spy)
    sim.run(3000)
    late = [ctx for ctx in spy.asked if ctx.observation.tick > 500]
    assert late
    assert all(ctx.fleet.drain_per_tick > 0 for ctx in late)
    assert all(0 <= ctx.fleet.min_battery <= ctx.fleet.mean_battery <= 100 for ctx in late)
    assert all(0 <= ctx.fleet.ticks_since_recall <= ctx.observation.tick for ctx in late)


# -- naming and metrics ----------------------------------------------------


def test_policy_specs_round_trip() -> None:
    assert split_policy_spec("nearest") == ("nearest", "hold", "none")
    assert split_policy_spec("fixed+anticipate") == ("fixed", "anticipate", "none")
    config = SimConfig()
    assert policy_label(build_policy("nearest", config), HoldIdlePolicy()) == "nearest"
    assert (
        policy_label(build_policy("fixed", config), AnticipateIdlePolicy())
        == "fixed+anticipate"
    )
    with pytest.raises(KeyError):
        split_policy_spec("nearest+teleport")
    with pytest.raises(KeyError):
        split_policy_spec("greedy")


def test_idle_policies_satisfy_the_protocol() -> None:
    for policy in (HoldIdlePolicy(), AnticipateIdlePolicy(), Spy()):
        assert isinstance(policy, IdlePolicy)


def test_risk_exposure_skips_the_warm_up() -> None:
    sim = Simulation(SimConfig(seed=1))
    sim.run(WARMUP_TICKS)
    assert summary_of(sim)["mean_risk_exposure"] is None  # no steady state yet

    sim.run(300)
    steady = [row["mean_info_value"] for row in sim.metrics.rows[WARMUP_TICKS:]]
    assert summary_of(sim)["mean_risk_exposure"] == pytest.approx(
        sum(steady) / len(steady), abs=1e-6
    )
