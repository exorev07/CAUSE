"""A* correctness: the planner must find optimal routes, respect obstacles, and
fail cleanly when a goal is walled off (a normal event when a manager drops a
no-fly zone on an asset)."""

from __future__ import annotations

import math

from cause.config import GridConfig
from cause.grid import Grid, ReservationTable
from cause.planner import PathPlanner, octile_distance
from cause.types import NoFlyZone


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


def test_reservations_are_respected_when_drone_id_given() -> None:
    grid = make_grid()
    reservations = ReservationTable()
    planner = PathPlanner(grid, reservations)

    # Wall off a single-file corridor, then reserve it at the arrival times.
    grid.add_obstacle_rect(0, 0, 20, 4)
    grid.add_obstacle_rect(0, 6, 20, 20)
    for t in range(1, 12):
        reservations.reserve((t, 5, 0), t, "other-drone")

    blocked = planner.plan((0, 5, 0), (11, 5, 0), drone_id="me", start_time=0)
    assert blocked is None

    # The drone holding the reservations is not blocked by its own claims.
    allowed = planner.plan((0, 5, 0), (11, 5, 0), drone_id="other-drone", start_time=0)
    assert allowed is not None


def test_vertical_edges_exist_only_in_multilayer_grids() -> None:
    """The 2.5D seam: inactive at layers=1, live the moment layers>1."""
    flat = make_grid(layers=1)
    assert all(n[0][2] == 0 for n in flat.neighbors((5, 5, 0)))

    stacked = make_grid(layers=3)
    neighbors = [n[0] for n in stacked.neighbors((5, 5, 1))]
    assert (5, 5, 0) in neighbors
    assert (5, 5, 2) in neighbors
