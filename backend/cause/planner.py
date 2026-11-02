"""A* path planning over the Grid.

Classical, not learned -- and deliberately so. The project's novelty is in what
a drone *bids*, not in how it flies. The planner's job is to return a real route
cost so that bidding is route-aware rather than straight-line-distance-aware.

Reservations are checked *during* search (not baked into the graph) because they
expire constantly; see grid.ReservationTable for why.
"""

from __future__ import annotations

import heapq
import math
from collections.abc import Callable
from dataclasses import dataclass

from .grid import DIAGONAL, Grid, ReservationTable
from .types import Cell

# A timed-search state: a cell and its tick slot, or None past the window.
Node = tuple[Cell, int | None]
Neighbors = Callable[[Cell], list[tuple[Cell, float]]]

# Search-cost multiplier on a no-fly cell crossed to get out of a zone that
# appeared on top of the drone (ADR 0018 §3). High enough that the way out is
# always the shortest one; the energy charged is the physical distance.
ESCAPE_FACTOR = 10.0


def occupancy(t0: float, t1: float) -> range:
    """Tick slots [k, k + 1) that the time interval [t0, t1] overlaps.

    The one rule both the timed search and the sim's reservations use (ADR 0014
    §2). A span that ends exactly on a slot boundary does not claim the next slot.
    """
    first = math.floor(t0)
    return range(first, max(first + 1, math.ceil(t1)))


def route_slots(
    pos: tuple[float, float, int],
    cells: list[Cell],
    start_time: float,
    speed: float,
    horizon: float,
    previous: Cell | None = None,
    wait_left: float = 0.0,
    ticks_per_layer: float = 0.0,
    alt: float | None = None,
) -> set[tuple[Cell, int]]:
    """Every (cell, slot) a drone at `pos` flying `cells` occupies before `horizon`.

    Each leg is split at its midpoint: the drone is in the cell it leaves for the
    first half and in the cell it enters for the second. A waypoint equal to the
    one before it (`previous` for the first) is one tick of hovering, the rule
    `drone.advance` flies; `wait_left` is what remains of a hover under way.
    A layer change takes `ticks_per_layer` per layer, measured from `alt` (the
    drone's continuous altitude, if it is mid-climb) for the first leg.
    """
    x, y, layer = pos
    here: Cell = (int(round(x)), int(round(y)), layer)
    z = float(layer) if alt is None else alt
    t = start_time
    out: set[tuple[Cell, int]] = set()
    for i, cell in enumerate(cells):
        if t >= horizon:
            break
        if cell == previous:
            hover = wait_left if i == 0 and wait_left > 0.0 else 1.0
            spans = [(cell, t, t + hover)]
            t += hover
        else:
            t1 = t + math.hypot(cell[0] - x, cell[1] - y) / speed
            if cell[2] != z:
                t1 += abs(cell[2] - z) * ticks_per_layer
                z = float(cell[2])
            mid = (t + t1) / 2
            spans = [(here, t, mid), (cell, mid, t1)]
            t = t1
            x, y = float(cell[0]), float(cell[1])
        previous = here = cell
        for c, a, b in spans:
            for slot in occupancy(a, b):
                if slot < horizon:
                    out.add((c, slot))
    return out


@dataclass(frozen=True)
class Path:
    """A planned route and its true cost.

    `cost` is what feeds the bid -- whatever route A* actually found, including
    every detour around an obstacle or no-fly zone. That is the point of
    route-aware bidding: the drone bids on the trip it will really make.

    With layers, `cost` is what A* minimised, layer preferences included, and
    `flight` is the physical cost of the same cells (ADR 0016 §3). Anything
    that reads a route as energy or distance uses `flight_cost`.
    """

    cells: list[Cell]
    cost: float
    flight: float | None = None  # None: the same as `cost` (a flat world)

    def __len__(self) -> int:
        return len(self.cells)

    @property
    def is_empty(self) -> bool:
        return not self.cells

    @property
    def flight_cost(self) -> float:
        """Distance plus climb energy, in cells of level flight. No preferences."""
        return self.cost if self.flight is None else self.flight


def octile_distance(a: Cell, b: Cell, per_layer: float = 0.0) -> float:
    """Admissible heuristic for 8-connected movement.

    Straight-line (Euclidean) would also be admissible but is looser, so it
    expands more nodes. Manhattan would *over*-estimate with diagonals allowed
    and could return non-optimal paths. `per_layer` must not exceed the
    cheapest layer change (`Grid.layer_heuristic`) or it stops being admissible.
    """
    dx = abs(a[0] - b[0])
    dy = abs(a[1] - b[1])
    dlayer = abs(a[2] - b[2])
    straight = max(dx, dy) - min(dx, dy)
    diagonal = min(dx, dy)
    return straight + 1.41421356 * diagonal + per_layer * dlayer


class PathPlanner:
    """Plans routes over a Grid, optionally respecting space-time reservations."""

    def __init__(self, grid: Grid, reservations: ReservationTable | None = None) -> None:
        self.grid = grid
        self.reservations = reservations
        # Per-tick memo: the auction asks for the same (drone, task) route many
        # times in one round, and A* is the expensive part of a tick.
        self._cache: dict[tuple[Cell, Cell], Path | None] = {}
        self._cache_revision = -1
        # Close-inspection assets are approached level (ADR 0016 §5): no layer
        # change within `approach_cells` of one. Empty in a flat world.
        self.level_goals: frozenset[Cell] = frozenset()
        self.approach_cells = 0

    def invalidate_cache(self) -> None:
        self._cache.clear()

    def _escape(self, start: Cell) -> Neighbors | None:
        """`grid.neighbors` plus a way out, for a search that starts inside a zone.

        The cells of the zones the drone is caught in become passable at
        ESCAPE_FACTOR times their cost, so the route takes the shortest way out
        and never cuts back through (ADR 0018 §3). None when `start` is not in a
        zone, which leaves every other search exactly as it was.
        """
        grid = self.grid
        cells = grid.escape_cells(start)
        if not cells:
            return None
        base = grid.neighbors
        vertical = grid.vertical

        def escaping(cell: Cell) -> list[tuple[Cell, float]]:
            out = base(cell)
            if cell != start and cell not in cells:
                return out
            x, y, layer = cell
            extra: list[tuple[Cell, float]] = []
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    nxt = (x + dx, y + dy, layer)
                    if (dx or dy) and nxt in cells:
                        length = DIAGONAL if dx and dy else 1.0
                        extra.append((nxt, length * ESCAPE_FACTOR))
            if grid.layers > 1:
                for dl, cost in ((-1, vertical.down_cells), (1, vertical.up_cells)):
                    nxt = (x, y, layer + dl)
                    if nxt in cells:
                        extra.append((nxt, cost * ESCAPE_FACTOR))
            return out + extra if extra else out

        return escaping

    def _neighbors_for(self, start: Cell, goal: Cell) -> Neighbors:
        """`grid.neighbors`, minus layer changes near a level-approach goal.

        Not applied when the drone already starts inside the approach zone off
        the goal's layer (a replan right next to the asset): it could not get
        down at all, and a route that exists beats a level one.

        A search that starts inside a no-fly zone also gets a way out (`_escape`).
        """
        neighbors = self._escape(start) or self.grid.neighbors
        if goal not in self.level_goals:
            return neighbors
        gx, gy, _ = goal
        radius = self.approach_cells
        if start[2] != goal[2] and max(abs(start[0] - gx), abs(start[1] - gy)) <= radius:
            return neighbors

        def level(cell: Cell) -> list[tuple[Cell, float]]:
            out = neighbors(cell)
            if max(abs(cell[0] - gx), abs(cell[1] - gy)) > radius:
                return out
            return [(n, c) for n, c in out if n[2] == cell[2]]

        return level

    def plan(self, start: Cell, goal: Cell, *, max_expansions: int = 20000) -> Path | None:
        """Cheapest route from `start` to `goal`, or None if unreachable.

        Returns a Path whose `cells` excludes `start` and ends at `goal`. Ignores
        reservations: this is what bids are priced on (ADR 0014 §4).
        """
        # Drop the memo whenever the world changed under us.
        if self._cache_revision != self.grid.revision:
            self._cache.clear()
            self._cache_revision = self.grid.revision

        key = (start, goal)
        if key in self._cache:
            return self._cache[key]
        result = self._search(start, goal, max_expansions)
        self._cache[key] = result
        return result

    def plan_timed(
        self,
        start: Cell,
        goal: Cell,
        *,
        drone_id: str,
        start_time: float,
        speed: float,
        window: int,
        max_waits: int,
        wait_cost: float = 1.0,
        visible: frozenset[str] | None = None,
        exempt: frozenset[Cell] = frozenset(),
        max_expansions: int = 20000,
    ) -> Path | None:
        """Route that avoids other drones' reservations for the next `window` ticks.

        Windowed cooperative A* (Silver 2005): states are (cell, tick slot) inside
        the window, so the search can hover (a repeated cell in `cells`, one tick
        each, at most `max_waits`), and plain cells past it. Occupancy follows
        `occupancy()`, the same rule the sim reserves with, so what the search
        avoids and what the table holds cannot drift apart. `exempt` cells (the
        base pads) are never checked. Not cached: the answer depends on who asks
        and when. With `window <= 0` this is exactly `plan()`.
        """
        if window <= 0 or self.reservations is None:
            return self.plan(start, goal, max_expansions=max_expansions)
        grid = self.grid
        table = self.reservations
        start = grid.clamp(start)
        goal = grid.clamp(goal)
        if start == goal:
            return Path(cells=[], cost=0.0)
        if grid.is_blocked(goal):
            return None
        horizon = start_time + window

        def free(cell: Cell, t0: float, t1: float) -> bool:
            if cell in exempt:
                return True
            for slot in occupancy(t0, t1):
                if slot >= horizon:
                    return True
                if not table.is_free(cell, slot, drone_id, visible):
                    return False
            return True

        def key(cell: Cell, t: float) -> Node:
            return (cell, math.floor(t) if t < horizon else None)

        # Fail fast when the goal is held through every slot the drone could
        # reach it in (someone is hovering on it): otherwise the search would
        # exhaust the window, and `max_expansions`, finding that out.
        earliest = start_time + octile_distance(start, goal) / speed
        if goal not in exempt and earliest + max_waits + 1 < horizon:
            first = math.floor(earliest)
            if all(
                not table.is_free(goal, slot, drone_id, visible)
                for slot in range(first, first + max_waits + 2)
            ):
                return None

        start_key = key(start, start_time)
        # node -> (distance flown, time, waits used, parent). With layers, the
        # search minimises cost (preferences included) while "distance flown"
        # and time stay physical: a climb takes ticks_per_layer, whatever it costs.
        info: dict[Node, tuple[float, float, int, Node | None]] = {
            start_key: (0.0, start_time, 0, None)
        }
        g_score: dict[Node, float] = {start_key: 0.0}
        # Escaping a zone, a step's cost is not its length (ESCAPE_FACTOR), so take
        # the length from geometry as the layered branch does.
        flat = grid.layers == 1 and not grid.is_blocked(start)
        per_layer = grid.layer_heuristic
        neighbors = self._neighbors_for(start, goal)
        open_heap: list[tuple[float, int, Node]] = [
            (octile_distance(start, goal, per_layer), 0, start_key)
        ]
        closed: set[Node] = set()
        seq = 0
        expansions = 0

        while open_heap:
            _, _, node = heapq.heappop(open_heap)
            if node in closed:
                continue
            cell = node[0]
            dist, t, waits, _ = info[node]
            if cell == goal:
                return self._reconstruct_timed(info, node, dist)
            closed.add(node)
            expansions += 1
            if expansions > max_expansions:
                return None
            g = g_score[node]
            in_window = t < horizon
            # The cell this drone arrived from, looking past any hovers. Inside
            # the window it may not step straight back there: pacing to and fro
            # would burn time until a held slot fell past the window, dodging
            # both the claim and the cap on waits. Hovering is the way to wait.
            came = info[node][3]
            while came is not None and came[0] == cell:
                came = info[came][3]
            back = came[0] if came is not None else None

            # cell, g, dist, waits, arrival time (None: from the distance, as flat)
            moves: list[tuple[Cell, float, float, int, float | None]] = []
            for neighbor, step_cost in neighbors(cell):
                arrival: float | None = None
                if flat:
                    length = step_cost
                    t1 = t + step_cost / speed
                elif neighbor[2] == cell[2]:
                    length = DIAGONAL if neighbor[0] != cell[0] and neighbor[1] != cell[1] else 1.0
                    t1 = t + length / speed
                else:
                    ticks, length = grid.edge_flight(cell, neighbor, speed)
                    t1 = arrival = t + ticks
                if in_window:
                    if neighbor == back:
                        continue
                    mid = (t + t1) / 2
                    # Leaving the start cell is always allowed: a drone cannot be
                    # anywhere else, and a claim on its own cell cannot be dodged.
                    if node != start_key and not free(cell, t, mid):
                        continue
                    if not free(neighbor, mid, t1):
                        continue
                moves.append((neighbor, g + step_cost, dist + length, waits, arrival))
            if in_window and waits < max_waits and free(cell, t, t + 1.0):
                moves.append((cell, g + wait_cost, dist, waits + 1, t + 1.0))

            for neighbor, tentative, new_dist, new_waits, arrival in moves:
                t1 = t + (new_dist - dist) / speed if arrival is None else arrival
                nkey = key(neighbor, t1)
                if nkey in closed or tentative >= g_score.get(nkey, math.inf):
                    continue
                g_score[nkey] = tentative
                info[nkey] = (new_dist, t1, new_waits, node)
                seq += 1
                heapq.heappush(
                    open_heap,
                    (tentative + octile_distance(neighbor, goal, per_layer), seq, nkey),
                )
        return None

    @staticmethod
    def _reconstruct_timed(
        info: dict[Node, tuple[float, float, int, Node | None]], node: Node, cost: float
    ) -> Path:
        cells: list[Cell] = []
        current: Node | None = node
        while current is not None:
            cells.append(current[0])
            current = info[current][3]
        cells.reverse()
        return Path(cells=cells[1:], cost=cost)  # drop the start cell

    def _search(self, start: Cell, goal: Cell, max_expansions: int) -> Path | None:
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

        escaping = grid.is_blocked(start)
        open_heap: list[tuple[float, int, Cell]] = [(octile_distance(start, goal), 0, start)]
        came_from: dict[Cell, Cell] = {}
        g_score: dict[Cell, float] = {start: 0.0}
        closed: set[Cell] = set()
        expansions = 0

        # The hottest loop in the simulation (~80% of a saturated tick), so names
        # are bound locally and octile_distance is inlined. The arithmetic is the
        # same expression in the same order, so every path is bit-identical.
        heappop, heappush = heapq.heappop, heapq.heappush
        neighbors, g_get = self._neighbors_for(start, goal), g_score.get
        gx, gy, gl = goal
        hl = grid.layer_heuristic  # 0.0 when flat, where dl is always 0 anyway
        inf = float("inf")

        while open_heap:
            _, steps, current = heappop(open_heap)
            if current in closed:
                continue
            if current == goal:
                path = self._reconstruct(came_from, current, g_score[current])
                # An escape's cost carries ESCAPE_FACTOR; energy must not.
                if grid.layers > 1 or escaping:
                    path = Path(path.cells, path.cost, grid.flight_cost(start, path.cells))
                return path

            closed.add(current)
            expansions += 1
            if expansions > max_expansions:
                # Bail rather than stall the tick. Treated as unreachable.
                return None

            g_current = g_score[current]
            for neighbor, step_cost in neighbors(current):
                if neighbor in closed:
                    continue

                tentative = g_current + step_cost
                if tentative < g_get(neighbor, inf):
                    g_score[neighbor] = tentative
                    came_from[neighbor] = current
                    nx, ny, nl = neighbor
                    dx = nx - gx if nx > gx else gx - nx
                    dy = ny - gy if ny > gy else gy - ny
                    dl = nl - gl if nl > gl else gl - nl
                    if dx > dy:
                        h = dx - dy + 1.41421356 * dy + hl * dl
                    else:
                        h = dy - dx + 1.41421356 * dx + hl * dl
                    heappush(open_heap, (tentative + h, steps + 1, neighbor))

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
