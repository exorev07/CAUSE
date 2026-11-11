"""Decommitment cost (roadmap item 18): a decommitted drone holds k ticks.

What the sweep leans on: the knob is charged exactly once per counted
reallocation (so a re-auction that hands a drone its own task back costs
nothing), a held drone really does not move, a safety return is never held,
firm commitment never pays it, and combinations it cannot honour are refused.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from cause.bidding.commitment import (
    OpportunismPolicy,
    PreemptPolicy,
    PreemptReauctionCostPolicy,
    PreemptReauctionKeepPolicy,
    PreemptReauctionPolicy,
    ReauctionPolicy,
)
from cause.config import AnomalyConfig, SimConfig
from cause.sim import Simulation, build_policy
from cause.types import DroneState, Task


def loaded(k: int, seed: int = 3) -> SimConfig:
    """The `anomaly` world, saturated with spikes, at decommit cost k."""
    config = SimConfig(seed=seed)
    return replace(
        config,
        assets=replace(config.assets, count=110, uncertainty_rate_max=0.0040),
        anomalies=AnomalyConfig(rate=0.01),
        commitment=replace(config.commitment, decommit_cost_ticks=k),
    )


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


class HoldSpy(Simulation):
    """Records every held drone's position around each movement step."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.held_moves: list[str] = []
        self.held_seen = 0
        self.holds = 0

    def _hold(self, drone) -> None:
        self.holds += 1
        super()._hold(drone)

    def _step_movement(self, dt: float) -> None:
        tick = self.state.tick
        held = {
            d.id: d.pos for d in self.state.drones.values()
            if d.held_until > tick and d.state != DroneState.RETURNING
        }
        super()._step_movement(dt)
        self.held_seen += len(held)
        self.held_moves += [i for i, pos in held.items() if self.state.drones[i].pos != pos]


def test_off_by_default() -> None:
    assert SimConfig().commitment.decommit_cost_ticks == 0


def test_refuses_negative_cost_and_reservations() -> None:
    with pytest.raises(ValueError, match=">= 0"):
        Simulation(loaded(-1))
    config = loaded(10)
    config = replace(config, reservations=replace(config.reservations, enabled=True))
    with pytest.raises(ValueError, match="reservations"):
        Simulation(config)


@pytest.mark.parametrize(
    "policy",
    [PreemptPolicy(), ReauctionPolicy(), OpportunismPolicy(), PreemptReauctionPolicy(),
     PreemptReauctionCostPolicy()],
)
def test_charged_once_per_reallocation_and_held_drones_stay_put(policy) -> None:
    k = 20
    config = loaded(k)
    sim = HoldSpy(config, policy=build_policy("urgency", config), commitment_policy=policy)
    sim.run(1500)
    assert sim.state.reallocations > 0
    # Only counted reallocations are charged: winning your own task back is free.
    # A re-hold inside a hold only extends it, so the total can fall short of k each.
    assert sim.holds == sim.state.reallocations
    assert 0 < sim.state.decommit_held_ticks <= k * sim.state.reallocations
    assert summary_of(sim)["decommit_held_ticks"] == sim.state.decommit_held_ticks
    assert sim.held_seen > 0
    assert sim.held_moves == []


def test_firm_commitment_never_pays() -> None:
    def run(k: int) -> dict:
        config = loaded(k)
        sim = Simulation(config, policy=build_policy("urgency", config))
        sim.run(1500)
        return summary_of(sim)

    assert run(40) == run(0)


def test_cost_slows_preemption_down() -> None:
    def response(k: int) -> float:
        config = loaded(k)
        sim = Simulation(config, policy=build_policy("urgency", config),
                         commitment_policy=PreemptPolicy())
        sim.run(2000)
        return summary_of(sim)["weighted_anomaly_response_ticks"]

    assert response(80) > response(0)


# -- the keep-urgent follow-up (Finding 47) -----------------------------------


class UrgentReleaseSpy(Simulation):
    """Counts drones a re-auction took off urgent work."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.urgent_released = 0

    def _step_reauction(self):
        released = super()._step_reauction()
        for held in released.values():
            task = self.state.tasks.get(held.task_id)
            if task is not None and self._is_urgent(task):
                self.urgent_released += 1
        return released


def test_keep_mode_never_reauctions_urgent_work() -> None:
    def urgent_released(policy) -> int:
        config = loaded(20)
        sim = UrgentReleaseSpy(config, policy=build_policy("urgency", config),
                               commitment_policy=policy)
        sim.run(1500)
        assert sim.state.reallocations > 0
        return sim.urgent_released

    assert urgent_released(PreemptReauctionPolicy()) > 0  # the loop Finding 47 found
    assert urgent_released(PreemptReauctionKeepPolicy()) == 0


def test_keep_mode_is_otherwise_the_two_sided_rule() -> None:
    keep = PreemptReauctionKeepPolicy().decide(None)  # type: ignore[arg-type]
    base = PreemptReauctionPolicy().decide(None)  # type: ignore[arg-type]
    assert base.reauction_urgent is True
    assert replace(keep, reauction_urgent=True) == base
    config = replace(SimConfig(seed=1), auction=replace(SimConfig().auction, resolver="cbba"))
    with pytest.raises(ValueError, match="ADR 0019"):
        Simulation(config, commitment_policy=PreemptReauctionKeepPolicy())


# -- the cost-aware two-sided rule (ADR 0023) ----------------------------------


class LeadSpy(Simulation):
    """Records every hold lead the auction priced."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.leads: list[float] = []

    def _hold_lead(self, drone, task) -> float:
        lead = super()._hold_lead(drone, task)
        self.leads.append(lead)
        return lead


def run_mode(policy, k: int, ticks: int = 1500, cls=Simulation):
    config = loaded(k)
    sim = cls(config, policy=build_policy("urgency", config), commitment_policy=policy)
    sim.run(ticks)
    return sim


def test_priced_mode_charges_nothing_at_zero_cost() -> None:
    sim = run_mode(PreemptReauctionCostPolicy(), 0, cls=LeadSpy)
    assert sim.leads and set(sim.leads) == {0.0}
    assert sim.state.reallocations > 0  # it still re-auctions and preempts


def test_cost_blind_modes_never_price_holds() -> None:
    sim = run_mode(PreemptReauctionPolicy(), 40, cls=LeadSpy)
    assert sim.leads and set(sim.leads) == {0.0}


def test_priced_mode_prices_holds_once_they_cost_time() -> None:
    sim = run_mode(PreemptReauctionCostPolicy(), 40, cls=LeadSpy)
    assert any(lead >= 40 for lead in sim.leads)


def test_priced_mode_decommits_far_less_when_holds_are_long() -> None:
    blind = run_mode(PreemptReauctionPolicy(), 160).state.reallocations
    priced = run_mode(PreemptReauctionCostPolicy(), 160).state.reallocations
    assert priced * 5 < blind  # Finding 47's churn loop: 5.9 per task at k = 160


def test_priced_mode_is_firm_when_a_hold_never_pays() -> None:
    sim = run_mode(PreemptReauctionCostPolicy(), 100_000)
    assert sim.state.preemptions == 0
    assert sim.state.reallocations == 0


def test_soonest_free_is_inf_with_nobody_busy() -> None:
    sim = Simulation(loaded(0), commitment_policy=PreemptReauctionCostPolicy())
    asset = next(iter(sim.state.assets.values()))
    task = Task(id="t", asset_id=asset.id, cell=asset.cell, info_value=1.0)
    assert all(d.current_task_id is None for d in sim.state.drones.values())
    assert sim._soonest_free(task, exclude="") == float("inf")


def test_priced_mode_refuses_bundles() -> None:
    config = replace(SimConfig(seed=1), auction=replace(SimConfig().auction, resolver="cbba"))
    with pytest.raises(ValueError, match="ADR 0019"):
        Simulation(config, commitment_policy=PreemptReauctionCostPolicy())
