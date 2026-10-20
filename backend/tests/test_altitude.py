"""2.5D altitude (ADR 0016): layer costs, climb physics, level approach, 3D separation.

The flat world must not notice any of it: every test of a layered grid has a
twin assertion, or a dedicated test, that `layers = 1` behaves exactly as before.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from cause import drone as drone_mod
from cause.config import AltitudeConfig, DroneConfig, GridConfig, ReservationConfig, SimConfig
from cause.grid import Grid
from cause.metrics import MetricsLogger
from cause.planner import PathPlanner, octile_distance, route_slots
from cause.separation import SeparationTracker
from cause.sim import Simulation
from cause.types import Drone, DroneState

V = Grid(GridConfig(layers=3)).vertical  # the default physics: 2.25 ticks, 11.25 / 4.5 cells


def layered(width: int = 60, height: int = 12, layers: int = 3) -> PathPlanner:
    return PathPlanner(Grid(GridConfig(width=width, height=height, layers=layers)))


def test_default_physics_matches_the_adr() -> None:
    assert math.isclose(V.ticks_per_layer, 2.25)
    assert math.isclose(V.up_cells, 11.25)  # drain_climb x 2.25 ticks, in level cells
    assert math.isclose(V.down_cells, 4.5)


def test_a_long_eastbound_leg_climbs_to_l1_and_comes_down_at_the_goal() -> None:
    path = layered().plan((0, 5, 0), (30, 5, 0))
    assert path is not None
    assert path.cells[0] == (0, 5, 1)  # climb in place first
    assert path.cells[-2:] == [(30, 5, 1), (30, 5, 0)]  # descend onto the asset
    assert {c[2] for c in path.cells[:-1]} == {1}
    # Nothing in it was a preference, so the search cost is the physical one.
    assert math.isclose(path.flight_cost, 30 + V.up_cells + V.down_cells)
    assert math.isclose(path.cost, path.flight_cost)


def test_a_long_westbound_leg_cruises_on_l2() -> None:
    path = layered().plan((30, 5, 0), (0, 5, 0))
    assert path is not None
    level = [c for c in path.cells if c[0] not in (0, 30)]
    assert level and all(c[2] == 2 for c in level)
    assert math.isclose(path.flight_cost, 30 + 2 * (V.up_cells + V.down_cells))


def test_a_short_hop_stays_low_and_its_flight_cost_excludes_the_low_penalty() -> None:
    path = layered().plan((0, 5, 0), (5, 5, 0))
    assert path is not None
    assert all(c[2] == 0 for c in path.cells)
    assert math.isclose(path.flight_cost, 5.0)  # what bids and the floor read
    assert math.isclose(path.cost, 5.0 * AltitudeConfig().low_factor)


def test_a_flat_path_has_no_separate_flight_cost() -> None:
    path = PathPlanner(Grid(GridConfig(width=20, height=20))).plan((0, 0, 0), (7, 3, 0))
    assert path is not None and path.flight is None
    assert path.flight_cost == path.cost


def test_the_layered_heuristic_stays_admissible() -> None:
    planner = layered(width=40, height=40)
    per_layer = planner.grid.layer_heuristic
    for goal in [(39, 0, 0), (0, 39, 0), (20, 31, 0), (3, 3, 2), (25, 8, 1)]:
        path = planner.plan((0, 0, 0), goal)
        assert path is not None
        assert octile_distance((0, 0, 0), goal, per_layer) <= path.cost + 1e-9


def test_a_close_inspection_asset_is_approached_level() -> None:
    planner = layered()
    goal = (30, 5, 0)
    planner.level_goals = frozenset({goal})
    planner.approach_cells = 3
    path = planner.plan((0, 5, 0), goal)
    assert path is not None
    near = [c for c in path.cells if max(abs(c[0] - goal[0]), abs(c[1] - goal[1])) <= 3]
    assert near and all(c[2] == 0 for c in near)  # down before the last three cells


def test_a_drone_already_inside_the_approach_zone_up_high_still_gets_down() -> None:
    planner = layered()
    goal = (30, 5, 0)
    planner.level_goals = frozenset({goal})
    planner.approach_cells = 3
    path = planner.plan((29, 5, 1), goal)
    assert path is not None and path.cells[-1] == goal


def test_obstacles_and_the_layered_world() -> None:
    grid = Grid(GridConfig(width=20, height=20, layers=3))
    grid.add_obstacle_rect(5, 5, 6, 6)
    assert all(grid.is_blocked((5, 5, layer)) for layer in range(3))  # a volume
    grid.add_obstacle_rect(10, 10, 11, 11, layer=0)
    assert grid.is_blocked((10, 10, 0)) and grid.is_free((10, 10, 1))


# -- motion ---------------------------------------------------------------------


def climbing_drone(path: list[tuple[int, int, int]]) -> Drone:
    drone = Drone(id="d", pos=(0.0, 0.0, 0), home_base=(0, 0, 0), speed=2.0,
                  state=DroneState.MOVING)
    drone_mod.assign_path(drone, path)
    return drone


def test_a_climb_takes_ticks_per_layer_and_pays_drain_climb() -> None:
    config = DroneConfig()
    drone = climbing_drone([(0, 0, 1)])
    drone_mod.advance(drone, 1.0, config, V.ticks_per_layer)
    assert math.isclose(drone.alt, 1 / V.ticks_per_layer)
    assert drone.pos[2] == 0  # still the layer it left
    assert math.isclose(drone.climb_ticks, 1.0)
    drone_mod.apply_battery(drone, 1.0, config)
    assert math.isclose(drone.battery, 100.0 - config.drain_climb)
    assert drone.climb_ticks == 0.0

    drone_mod.advance(drone, 1.0, config, V.ticks_per_layer)
    arrived = drone_mod.advance(drone, 1.0, config, V.ticks_per_layer)
    assert drone.alt == 1.0 and drone.pos[2] == 1
    assert arrived


def test_route_slots_reserve_the_schedule_a_climb_flies() -> None:
    """Up one layer (2.25 ticks), then one cell east (0.5): both agree on timing."""
    cells = [(0, 0, 1), (1, 0, 1)]
    slots = route_slots((0.0, 0.0, 0), cells, 0, 2.0, 20,
                        ticks_per_layer=V.ticks_per_layer)
    assert ((0, 0, 0), 0) in slots and ((0, 0, 1), 2) in slots
    assert ((1, 0, 1), 2) in slots and ((1, 0, 1), 1) not in slots

    drone = climbing_drone(cells)
    for _ in range(2):
        drone_mod.advance(drone, 1.0, DroneConfig(), V.ticks_per_layer)
    assert drone.pos[:2] == (0.0, 0.0) and drone.alt < 1.0  # still climbing at t = 2
    drone_mod.advance(drone, 1.0, DroneConfig(), V.ticks_per_layer)
    assert drone.pos == (1.0, 0.0, 1)  # there by t = 2.75


def test_arrival_needs_the_right_altitude() -> None:
    drone = climbing_drone([(3, 0, 1)])
    drone.pos, drone.alt = (3.0, 0.0, 1), 1.0
    assert not drone_mod.is_at(drone, (3, 0, 0))  # cruising over the asset
    drone.pos, drone.alt = (3.0, 0.0, 0), 0.0
    assert drone_mod.is_at(drone, (3, 0, 0))


# -- separation -----------------------------------------------------------------


def test_drones_level_on_adjacent_layers_are_separated_at_one_cell() -> None:
    sim = Simulation(SimConfig(seed=1))
    pads = [b.cell for b in sim.state.base_stations]
    a, b = sim.state.drones["d-00"], sim.state.drones["d-01"]
    a.state = b.state = DroneState.MOVING

    layered_tracker = SeparationTracker(1.0, pads, [], spacing=1.5)
    a.pos, a.alt = (50.0, 50.0, 0), 0.0
    b.pos, b.alt = (50.0, 50.0, 1), 1.0
    layered_tracker.observe(sim.state, {"d-00": (49.0, 50.0, 0.0), "d-01": (49.0, 50.0, 1.5)})
    assert sim.state.separation_events == 0
    assert sim.state.separation_events_loose == 1  # 1.5 cells apart: inside 2 cells

    b.pos, b.alt = (50.0, 50.5, 0), 0.0  # now the same layer, half a cell apart
    layered_tracker.observe(sim.state, {"d-00": (49.0, 50.0, 0.0), "d-01": (49.0, 50.5, 0.0)})
    assert sim.state.separation_events == 1
    assert sim.state.separation_vertical == 0


# -- the sim --------------------------------------------------------------------


def run(config: SimConfig, ticks: int) -> dict:
    sim = Simulation(config, metrics=MetricsLogger())
    sim.run(ticks)
    summary = sim.metrics.summarise(sim.state, config, "fixed")
    summary.pop("run_id")
    return summary


def test_altitude_settings_change_nothing_in_a_flat_world() -> None:
    base = SimConfig(seed=3)
    tweaked = replace(
        base,
        altitude=AltitudeConfig(low_factor=9.0, heading_factor=4.0, low_obstacle_fraction=0.5),
        drones=replace(base.drones, climb_speed=0.1),
    )
    assert run(base, 400) == run(tweaked, 400)


def test_halo_claims_the_cells_around_a_route() -> None:
    config = replace(SimConfig(seed=1), reservations=ReservationConfig(enabled=True, halo=True))
    sim = Simulation(config)
    drone = sim.state.drones["d-00"]
    drone.state = DroneState.MOVING
    drone.pos = (40.0, 40.0, 0)
    drone_mod.assign_path(drone, [(41, 40, 0), (42, 40, 0)])
    sim._publish(drone, 0, 20)
    table = sim.reservations
    assert not table.is_free((41, 41, 0), 0, "other", None)  # a neighbour, not the route
    assert table.is_free((41, 41, 0), 0, "d-00", None)  # never blocks the drone itself


@pytest.mark.parametrize("reservations", [False, True])
def test_a_layered_fleet_climbs_works_and_strands_nobody(reservations: bool) -> None:
    base = SimConfig(seed=5)
    config = replace(
        base,
        grid=replace(base.grid, layers=3),
        reservations=ReservationConfig(enabled=reservations),
    )
    sim = Simulation(config, metrics=MetricsLogger())
    assert sim.planner.level_goals  # some assets need a level approach
    peak = 0
    for _ in range(800):
        sim.tick()
        peak = max(peak, max(d.pos[2] for d in sim.state.drones.values()))
    assert peak == 2  # westbound legs reached L2
    assert sim.state.climb_ticks > 0
    assert sim.state.cruise_distance > 0
    assert not any(d.state == DroneState.GROUNDED for d in sim.state.drones.values())
    assert sum(d.tasks_completed for d in sim.state.drones.values()) > 0
