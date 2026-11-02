"""A* correctness: the planner must find optimal routes, respect obstacles, and
fail cleanly when a goal is walled off (a normal event when a manager drops a
no-fly zone on an asset)."""

from __future__ import annotations

import math

from cause import drone as drone_mod
from cause.config import DroneConfig, GridConfig
from cause.grid import Grid, ReservationTable
from cause.planner import PathPlanner, occupancy, octile_distance, route_slots
from cause.types import Drone, DroneState, NoFlyZone


def make_grid(width: int = 20, height: int = 20, layers: int = 1) -> Grid:
    return Grid(GridConfig(width=width, height=height, layers=layers))


def test_straight_line_path_is_optimal() -> None:
    planner = PathPlanner(make_grid())
    path = planner.plan((0, 0, 0), (5, 0, 0))
    assert path is not None
    assert path.cells[-1] == (5, 0, 0)
    assert (0, 0, 0) not in path.cells  # start is excluded
    assert math.isclose(path.cost, 5.0)


def test_diagonal_path_uses_diagonal_cost() -> None:
    planner = PathPlanner(make_grid())
    path = planner.plan((0, 0, 0), (4, 4, 0))
    assert path is not None
    assert len(path.cells) == 4  # four diagonal steps, not eight orthogonal ones
    assert math.isclose(path.cost, 4 * 1.41421356, rel_tol=1e-6)


def test_path_routes_around_obstacle() -> None:
    grid = make_grid()
    # A wall across the middle with a gap at the top.
    grid.add_obstacle_rect(5, 0, 5, 15)
    planner = PathPlanner(grid)

    path = planner.plan((0, 8, 0), (10, 8, 0))
    assert path is not None
    assert all(cell[0] != 5 or cell[1] > 15 for cell in path.cells)
    # Detouring must cost more than the blocked straight line would have.
    assert path.cost > 10.0


def test_unreachable_goal_returns_none() -> None:
    grid = make_grid()
    # Fully enclose the goal.
    grid.add_obstacle_rect(8, 8, 12, 8)
    grid.add_obstacle_rect(8, 12, 12, 12)
    grid.add_obstacle_rect(8, 8, 8, 12)
    grid.add_obstacle_rect(12, 8, 12, 12)
    planner = PathPlanner(grid)

    assert planner.plan((0, 0, 0), (10, 10, 0)) is None


def test_blocked_goal_returns_none() -> None:
    grid = make_grid()
    grid.add_obstacle_rect(10, 10, 10, 10)
    planner = PathPlanner(grid)
    assert planner.plan((0, 0, 0), (10, 10, 0)) is None


def test_same_start_and_goal_is_empty_zero_cost_path() -> None:
    planner = PathPlanner(make_grid())
    path = planner.plan((3, 3, 0), (3, 3, 0))
    assert path is not None
    assert path.is_empty
    assert path.cost == 0.0


def test_no_fly_zone_blocks_and_bumps_revision() -> None:
    grid = make_grid()
    planner = PathPlanner(grid)

    before = planner.plan((0, 10, 0), (19, 10, 0))
    assert before is not None
    rev_before = grid.revision

    grid.add_no_fly_zone(
        NoFlyZone(
            id="nfz-1",
            polygon_cells=[(10, y) for y in range(0, 18)],
            blocked_layers=[0],
            label="test",
        )
    )
    assert grid.revision == rev_before + 1  # drones replan off this

    after = planner.plan((0, 10, 0), (19, 10, 0))
    assert after is not None
    assert after.cost > before.cost  # forced around the zone
    assert all(cell[0] != 10 or cell[1] >= 18 for cell in after.cells)


def test_removing_overlapping_zone_keeps_the_other() -> None:
    """Zones can overlap, so removing one must not punch a hole in another."""
    grid = make_grid()
    cells = [(7, 7)]
    grid.add_no_fly_zone(NoFlyZone(id="a", polygon_cells=cells, blocked_layers=[0]))
    grid.add_no_fly_zone(NoFlyZone(id="b", polygon_cells=cells, blocked_layers=[0]))

    assert grid.is_blocked((7, 7, 0))
    assert grid.remove_no_fly_zone("a")
    assert grid.is_blocked((7, 7, 0))  # still blocked by zone b
    assert grid.remove_no_fly_zone("b")
    assert grid.is_free((7, 7, 0))


def test_remove_unknown_zone_is_false() -> None:
    assert make_grid().remove_no_fly_zone("nope") is False


def test_heuristic_is_admissible_on_open_grid() -> None:
    """A* only returns optimal paths if h never overestimates true cost."""
    grid = make_grid(30, 30)
    planner = PathPlanner(grid)
    for goal in [(7, 0, 0), (0, 9, 0), (12, 12, 0), (29, 3, 0), (5, 23, 0)]:
        path = planner.plan((0, 0, 0), goal)
        assert path is not None
        assert octile_distance((0, 0, 0), goal) <= path.cost + 1e-9


def test_cache_is_invalidated_when_grid_changes() -> None:
    grid = make_grid()
    planner = PathPlanner(grid)
    first = planner.plan((0, 10, 0), (19, 10, 0))
    assert first is not None

    grid.add_no_fly_zone(
        NoFlyZone(
            id="nfz-2",
            polygon_cells=[(10, y) for y in range(0, 18)],
            blocked_layers=[0],
        )
    )
    second = planner.plan((0, 10, 0), (19, 10, 0))
    assert second is not None
    assert second.cost > first.cost  # a stale cached path would fail this


def corridor() -> tuple[Grid, ReservationTable, PathPlanner]:
    """A single-file corridor along y = 5: no way round, only waiting."""
    grid = make_grid()
    grid.add_obstacle_rect(0, 0, 20, 4)
    grid.add_obstacle_rect(0, 6, 20, 20)
    reservations = ReservationTable()
    return grid, reservations, PathPlanner(grid, reservations)


def timed(planner: PathPlanner, start, goal, drone_id: str = "me", **kw):
    args = {"start_time": 0, "speed": 1.0, "window": 20, "max_waits": 5} | kw
    return planner.plan_timed(start, goal, drone_id=drone_id, **args)


def test_a_cell_held_for_the_whole_window_blocks_the_corridor() -> None:
    _, reservations, planner = corridor()
    for slot in range(0, 30):
        reservations.reserve((5, 5, 0), slot, "other-drone")
    assert timed(planner, (0, 5, 0), (11, 5, 0)) is None
    # The drone holding the reservations is not blocked by its own claims.
    assert timed(planner, (0, 5, 0), (11, 5, 0), drone_id="other-drone") is not None


def test_the_search_hovers_rather_than_fly_into_a_held_slot() -> None:
    _, reservations, planner = corridor()
    for slot in range(0, 4):
        reservations.reserve((3, 5, 0), slot, "other-drone")
    path = timed(planner, (0, 5, 0), (6, 5, 0))
    assert path is not None
    flown_cells = [(0, 5, 0), *path.cells]
    hovers = sum(a == b for a, b in zip(flown_cells, flown_cells[1:], strict=False))
    assert hovers >= 1
    # Whatever it chose, the route it will fly never enters a slot it was refused.
    flown = route_slots((0.0, 5.0, 0), path.cells, 0, 1.0, 20, previous=(0, 5, 0))
    assert not any(cell == (3, 5, 0) and slot < 4 for cell, slot in flown)
    assert math.isclose(path.cost, 6.0)  # hovering is not distance flown


def test_claims_of_drones_out_of_earshot_are_invisible() -> None:
    _, reservations, planner = corridor()
    for slot in range(0, 30):
        reservations.reserve((5, 5, 0), slot, "far-drone")
    assert timed(planner, (0, 5, 0), (11, 5, 0), visible=frozenset({"me"})) is not None
    assert timed(planner, (0, 5, 0), (11, 5, 0), visible=frozenset({"me", "far-drone"})) is None


def test_waits_are_capped_and_claims_past_the_window_are_ignored() -> None:
    _, reservations, planner = corridor()
    for slot in range(0, 8):
        reservations.reserve((2, 5, 0), slot, "other-drone")
    # Eight held slots need more than the five waits allowed.
    assert timed(planner, (0, 5, 0), (6, 5, 0)) is None
    assert timed(planner, (0, 5, 0), (6, 5, 0), max_waits=10) is not None
    # With a 1-tick window the far claims are not searched at all.
    assert timed(planner, (0, 5, 0), (6, 5, 0), window=1) is not None


def test_timed_search_with_no_claims_costs_what_plain_a_star_does() -> None:
    grid = make_grid()
    grid.add_obstacle_rect(8, 0, 10, 15)
    planner = PathPlanner(grid, ReservationTable())
    plain = planner.plan((0, 0, 0), (19, 3, 0))
    reserved = timed(planner, (0, 0, 0), (19, 3, 0))
    assert plain is not None and reserved is not None
    assert math.isclose(plain.cost, reserved.cost)


def test_a_zero_window_is_exactly_the_plain_planner() -> None:
    _, reservations, planner = corridor()
    reservations.reserve((3, 5, 0), 2, "other-drone")
    assert timed(planner, (0, 5, 0), (9, 5, 0), window=0) == planner.plan((0, 5, 0), (9, 5, 0))


def test_slots_follow_ticks_not_steps() -> None:
    """At speed 2 a drone covers two cells a tick, so cell 4 is reached in slot 1."""
    cells = [(1, 0, 0), (2, 0, 0), (3, 0, 0), (4, 0, 0)]
    slots = route_slots((0.0, 0.0, 0), cells, 0, 2.0, 20, previous=(0, 0, 0))
    assert ((0, 0, 0), 0) in slots
    assert ((4, 0, 0), 1) in slots
    assert not any(slot >= 2 for _, slot in slots)
    # A repeated waypoint is one tick of hovering, pushing the rest back a slot.
    hover = route_slots((0.0, 0.0, 0), [(1, 0, 0), (1, 0, 0), (2, 0, 0)], 0, 2.0, 20,
                        previous=(0, 0, 0))
    assert ((1, 0, 0), 1) in hover
    assert ((2, 0, 0), 1) in hover


def test_occupancy_slots_are_half_open() -> None:
    assert list(occupancy(0.0, 0.5)) == [0]
    assert list(occupancy(0.5, 1.0)) == [0]  # ending on a boundary claims no more
    assert list(occupancy(0.75, 1.25)) == [0, 1]


def test_a_drone_hovers_one_tick_on_a_repeated_waypoint() -> None:
    """The movement model flies exactly the schedule route_slots reserves."""
    drone = Drone(id="d", pos=(0.0, 0.0, 0), home_base=(0, 0, 0), speed=2.0,
                  state=DroneState.MOVING)
    drone_mod.assign_path(drone, [(1, 0, 0), (1, 0, 0), (2, 0, 0)])
    drone_mod.advance(drone, 1.0, DroneConfig())
    # Half a tick to reach (1, 0), then half of the one-tick hover.
    assert drone.pos[:2] == (1.0, 0.0)
    drone_mod.advance(drone, 1.0, DroneConfig())
    # The other half of the hover, then half a tick to (2, 0).
    assert drone.pos[:2] == (2.0, 0.0)


def test_a_plain_route_never_hovers_even_when_rounding_reaches_the_next_cell() -> None:
    """Off-mode bit-identity: wait-ness is fixed at planning, not read off rounding."""
    drone = Drone(id="d", pos=(0.0, 0.0, 0), home_base=(0, 0, 0), speed=0.6,
                  state=DroneState.MOVING)
    drone_mod.assign_path(drone, [(1, 0, 0), (2, 0, 0)])
    drone_mod.advance(drone, 1.0, DroneConfig())  # x = 0.6 rounds to cell (1, 0)
    assert drone.cell == (1, 0, 0)
    drone_mod.advance(drone, 1.0, DroneConfig())
    assert math.isclose(drone.pos[0], 1.2)


def test_vertical_edges_exist_only_in_multilayer_grids() -> None:
    """The 2.5D seam: inactive at layers=1, live the moment layers>1."""
    flat = make_grid(layers=1)
    assert all(n[0][2] == 0 for n in flat.neighbors((5, 5, 0)))

    stacked = make_grid(layers=3)
    neighbors = [n[0] for n in stacked.neighbors((5, 5, 1))]
    assert (5, 5, 0) in neighbors
    assert (5, 5, 2) in neighbors


# -- escaping a zone that appeared on top of the drone (ADR 0018 §3) ---------


def zone(zid: str, x0: int, y0: int, x1: int, y1: int, layers=(0,)) -> NoFlyZone:
    cells = [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return NoFlyZone(id=zid, polygon_cells=cells, blocked_layers=list(layers))


def test_a_drone_deep_inside_a_zone_takes_the_shortest_way_out() -> None:
    """Without the escape, a drone two cells deep has no legal first move at all."""
    grid = make_grid()
    grid.add_no_fly_zone(zone("z", 5, 5, 14, 14))
    path = PathPlanner(grid).plan((7, 10, 0), (0, 10, 0))
    assert path is not None
    inside = [c for c in path.cells if grid.is_blocked(c)]
    assert inside == [(6, 10, 0), (5, 10, 0)]  # straight out the near side
    assert all(not grid.is_blocked(c) for c in path.cells[len(inside):])
    # Energy is the distance flown, not the escape penalty in the search cost.
    assert math.isclose(path.flight_cost, 7.0)
    assert path.cost > path.flight_cost


def test_an_escape_never_crosses_a_zone_the_drone_is_not_in() -> None:
    grid = make_grid()
    grid.add_no_fly_zone(zone("in", 5, 5, 14, 14))
    grid.add_no_fly_zone(zone("other", 0, 0, 19, 4))  # a band below, touching
    cells = grid.escape_cells((10, 6, 0))
    assert (10, 6, 0) in cells
    assert not any(c[1] <= 4 for c in cells)
    path = PathPlanner(grid).plan((10, 6, 0), (10, 19, 0))
    assert path is not None
    assert all(c[1] > 4 for c in path.cells)


def test_outside_a_zone_nothing_changes() -> None:
    grid = make_grid()
    grid.add_no_fly_zone(zone("z", 5, 5, 14, 14))
    assert grid.escape_cells((2, 2, 0)) == frozenset()
    path = PathPlanner(grid).plan((2, 10, 0), (17, 10, 0))
    assert path is not None
    assert not any(grid.is_blocked(c) for c in path.cells)
    assert path.flight is None  # a flat world's plain route, exactly as before


def test_a_goal_inside_the_zone_stays_unreachable() -> None:
    grid = make_grid()
    grid.add_no_fly_zone(zone("z", 5, 5, 14, 14))
    assert PathPlanner(grid).plan((7, 10, 0), (12, 10, 0)) is None


def test_the_timed_search_escapes_too_and_charges_distance() -> None:
    grid = make_grid()
    grid.add_no_fly_zone(zone("z", 5, 5, 14, 14))
    planner = PathPlanner(grid, ReservationTable())
    path = timed(planner, (7, 10, 0), (0, 10, 0))
    assert path is not None
    assert path.cells[:2] == [(6, 10, 0), (5, 10, 0)]
    assert math.isclose(path.flight_cost, 7.0)


def test_heading_is_a_compass_bearing() -> None:
    """Grid y grows northwards (latitude), so +y is 0 degrees and +x is 90."""
    expected = {(0, 1): 0.0, (1, 0): 90.0, (0, -1): 180.0, (-1, 0): 270.0, (1, 1): 45.0}
    for (dx, dy), bearing in expected.items():
        drone = Drone(id="d", pos=(5.0, 5.0, 0), home_base=(0, 0, 0), speed=0.5,
                      state=DroneState.MOVING)
        drone_mod.assign_path(drone, [(5 + dx, 5 + dy, 0)])
        drone_mod.advance(drone, 1.0, DroneConfig())
        assert math.isclose(drone.heading, bearing), (dx, dy, drone.heading)
