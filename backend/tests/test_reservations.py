"""Space-time reservations and the separation metric (ADR 0014).

What the paper leans on: off (or with a zero window) nothing changes; the
separation metric is read-only and catches drones that cross between samples;
reservations never refuse a flight, so a return home is never blocked; and on,
they cut the cell-level conflicts the table forbids.
"""

from __future__ import annotations

from dataclasses import replace

from cause.config import AnomalyConfig, ReservationConfig, SimConfig
from cause.separation import SeparationTracker, closest_approach
from cause.sim import Simulation, build_policy
from cause.types import DroneState


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


def busy(seed: int, **reservations: object) -> SimConfig:
    """The `anomaly` world, where Finding 31 found the conflicts."""
    config = SimConfig(seed=seed)
    return replace(
        config,
        assets=replace(config.assets, count=110, uncertainty_rate_max=0.0040),
        anomalies=AnomalyConfig(rate=0.01),
        reservations=replace(ReservationConfig(), **reservations),
    )


def run(config: SimConfig, ticks: int) -> Simulation:
    sim = Simulation(config, policy=build_policy("nearest", config))
    sim.run(ticks)
    return sim


# -- the metric -----------------------------------------------------------------


def test_closest_approach_catches_a_crossing_between_samples() -> None:
    # Head-on at 2 cells/tick: 1 cell apart before, 1 cell apart (swapped) after.
    dist, t = closest_approach((0.0, 0.0), (2.0, 0.0), (1.0, 0.0), (-1.0, 0.0))
    assert dist < 1e-9
    assert 0.0 < t < 1.0


def test_one_long_encounter_is_one_event() -> None:
    sim = Simulation(SimConfig(seed=1))
    tracker = SeparationTracker(1.0, [b.cell for b in sim.state.base_stations], [])
    a, b = sim.state.drones["d-00"], sim.state.drones["d-01"]
    a.state = b.state = DroneState.MOVING
    for step in range(5):  # flying side by side, half a cell apart
        a.pos, b.pos = (20.0 + step, 20.0, 0), (20.0 + step, 20.5, 0)
        before = {"d-00": (19.0 + step, 20.0), "d-01": (19.0 + step, 20.5)}
        tracker.observe(sim.state, before)
    assert sim.state.separation_events == 1
    assert sim.state.separation_pair_ticks == 5
    assert sim.state.separation_where["en_route"] == 1


def test_drones_on_a_pad_are_not_in_conflict() -> None:
    sim = Simulation(SimConfig(seed=1))
    # Every drone starts IDLE on its base: a crowd of pads, not a conflict.
    sim.separation.observe(sim.state, {d.id: d.pos[:2] for d in sim.state.drones.values()})
    assert sim.state.separation_events == 0
    assert sim.state.airborne_ticks == 0


# -- off changes nothing ------------------------------------------------------


def test_a_zero_window_reproduces_reservations_off_exactly() -> None:
    off = summary_of(run(busy(4), ticks=700))
    zero = summary_of(run(busy(4, enabled=True, window_ticks=0), ticks=700))
    assert off == zero
    assert off["reservation_entries_per_drone_tick"] == 0.0
    assert off["reservation_failures"] == 0


def test_the_metric_is_measured_with_reservations_off() -> None:
    summary = summary_of(run(busy(2), ticks=1500))
    assert summary["airborne_drone_ticks"] > 0
    # Finding 31: `anomaly` at 10 drones has conflicts to find.
    assert summary["separation_events"] > 0


# -- on -------------------------------------------------------------------------


def test_reservations_cut_cell_conflicts_without_grounding_anyone() -> None:
    off = summary_of(run(busy(3), ticks=2000))
    on = summary_of(run(busy(3, enabled=True), ticks=2000))
    assert on["reservation_entries_per_drone_tick"] > 0
    assert on["drones_grounded"] == 0
    assert on["tasks_completed"] > 0.9 * off["tasks_completed"]
    assert on["vertex_conflicts"] + on["swap_conflicts"] < max(
        1, off["vertex_conflicts"] + off["swap_conflicts"]
    )


def test_a_return_home_is_never_refused_by_the_table() -> None:
    sim = Simulation(busy(1, enabled=True))
    sim.run(5)
    drone = sim.state.drones["d-00"]
    x, y, _ = sim._nearest_free((60, 60, 0))
    drone.pos = (float(x), float(y), 0)
    # Claim every cell around the drone for the whole window: no reserved route.
    for dx in range(-3, 4):
        for dy in range(-3, 4):
            for slot in range(sim.state.tick - 1, sim.state.tick + 30):
                sim.reservations.reserve((x + dx, y + dy, 0), slot, "blocker")
    sim._force_return(drone, "low_battery")
    assert drone.state == DroneState.RETURNING
    assert drone.path and drone.path[-1] == drone.home_base
    assert sim.state.reservation_failures >= 1


def test_a_returning_drone_never_plans_a_hover() -> None:
    sim = Simulation(busy(5, enabled=True))
    sim.run(5)
    drone = sim.state.drones["d-01"]
    x, y, _ = sim._nearest_free((60, 60, 0))
    drone.pos = (float(x), float(y), 0)
    for slot in range(sim.state.tick - 1, sim.state.tick + 30):
        sim.reservations.reserve((x + 1, y, 0), slot, "blocker")
    sim._force_return(drone, "low_battery")
    cells = [(x, y, 0), *drone.path]
    assert all(a != b for a, b in zip(cells, cells[1:], strict=False))


def test_reserved_runs_are_deterministic() -> None:
    a = summary_of(run(busy(6, enabled=True), ticks=600))
    b = summary_of(run(busy(6, enabled=True), ticks=600))
    assert a == b
