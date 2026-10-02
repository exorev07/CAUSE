"""A* path planning over the Grid.

Classical, not learned -- and deliberately so. The project's novelty is in what
a drone *bids*, not in how it flies. The planner's job is to return a real route
cost so that bidding is route-aware rather than straight-line-distance-aware.

Reservations are checked *during* search (not baked into the graph) because they
expire constantly; see grid.ReservationTable for why.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass

from .grid import Grid, ReservationTable
from .types import Cell


@dataclass(frozen=True)
class Path:
    """A planned route and its true cost.

    `cost` is what feeds the bid -- whatever route A* actually found, including
    every detour around an obstacle or no-fly zone. That is the point of
    route-aware bidding: the drone bids on the trip it will really make.
    """

    cells: list[Cell]
    cost: float

    def __len__(self) -> int:
        return len(self.cells)

    @property
    def is_empty(self) -> bool:
        return not self.cells


def octile_distance(a: Cell, b: Cell) -> float:
    """Admissible heuristic for 8-connected movement.

    Straight-line (Euclidean) would also be admissible but is looser, so it
    expands more nodes. Manhattan would *over*-estimate with diagonals allowed
    and could return non-optimal paths.
    """
    dx = abs(a[0] - b[0])
    dy = abs(a[1] - b[1])
    dlayer = abs(a[2] - b[2])
    straight = max(dx, dy) - min(dx, dy)
    diagonal = min(dx, dy)
    return straight + 1.41421356 * diagonal + 2.5 * dlayer


class PathPlanner:
    """Plans routes over a Grid, optionally respecting space-time reservations."""

    def __init__(self, grid: Grid, reservations: ReservationTable | None = None) -> None:
        self.grid = grid
        self.reservations = reservations
        # Per-tick memo: the auction asks for the same (drone, task) route many
        # times in one round, and A* is the expensive part of a tick.
        self._cache: dict[tuple[Cell, Cell], Path | None] = {}
        self._cache_revision = -1

    def invalidate_cache(self) -> None:
        self._cache.clear()

    def plan(
        self,
        start: Cell,
        goal: Cell,
        *,
        drone_id: str | None = None,
        start_time: int = 0,
        max_expansions: int = 20000,
    ) -> Path | None:
        """Cheapest route from `start` to `goal`, or None if unreachable.

        Returns a Path whose `cells` excludes `start` and ends at `goal`.
        """
        # Drop the memo whenever the world changed under us.
        if self._cache_revision != self.grid.revision:
            self._cache.clear()
            self._cache_revision = self.grid.revision

        # Only cache plain queries: reservation-aware ones depend on start_time
        # and on who is asking, so they are not interchangeable.
        cacheable = drone_id is None
        key = (start, goal)
        if cacheable and key in self._cache:
            return self._cache[key]

        result = self._search(start, goal, drone_id, start_time, max_expansions)
        if cacheable:
            self._cache[key] = result
        return result

    def _search(
        self,
        start: Cell,
        goal: Cell,
        drone_id: str | None,
        start_time: int,
        max_expansions: int,
    ) -> Path | None:
        grid = self.grid
        start = grid.clamp(start)
        goal = grid.clamp(goal)

        if start == goal:
            return Path(cells=[], cost=0.0)

        # An unreachable goal is a normal outcome, not an error: a manager can
        # drop a no-fly zone right on top of an asset. The caller releases the
        # task back to OPEN and the fleet re-auctions it.
        if grid.is_blocked(goal):
            return None

        open_heap: list[tuple[float, int, Cell]] = [(octile_distance(start, goal), 0, start)]
        came_from: dict[Cell, Cell] = {}
        g_score: dict[Cell, float] = {start: 0.0}
        closed: set[Cell] = set()
        expansions = 0

        while open_heap:
            _, steps, current = heapq.heappop(open_heap)
            if current in closed:
                continue
            if current == goal:
                return self._reconstruct(came_from, current, g_score[current])

            closed.add(current)
            expansions += 1
            if expansions > max_expansions:
                # Bail rather than stall the tick. Treated as unreachable.
                return None

            for neighbor, step_cost in grid.neighbors(current):
                if neighbor in closed:
                    continue

                if self.reservations is not None and drone_id is not None:
                    arrival = start_time + steps + 1
                    if not self.reservations.is_free(neighbor, arrival, drone_id):
                        continue

                tentative = g_score[current] + step_cost
                if tentative < g_score.get(neighbor, float("inf")):
                    g_score[neighbor] = tentative
                    came_from[neighbor] = current
                    priority = tentative + octile_distance(neighbor, goal)
                    heapq.heappush(open_heap, (priority, steps + 1, neighbor))

        return None

    @staticmethod
    def _reconstruct(came_from: dict[Cell, Cell], goal: Cell, cost: float) -> Path:
        cells = [goal]
        node = goal
        while node in came_from:
            node = came_from[node]
            cells.append(node)
        cells.reverse()
        return Path(cells=cells[1:], cost=cost)  # drop the start cell
