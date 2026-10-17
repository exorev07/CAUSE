"""Loss-of-separation metric (ADR 0014 §1).

Read-only: it looks at where drones were before and after each tick's movement
and changes nothing, so it runs whether reservations are on or off and cannot
alter a run.

Two airborne drones are in conflict on a tick when their closest approach over
that tick, both moving at constant velocity along the straight segment from
old to new position, is below the separation threshold. At 2 cells/tick a check
of end-of-tick positions alone would miss drones that cross between samples.
The straight segment ignores a turn at a waypoint mid-tick; the error is under
a cell. Counted as events: a pair in conflict for 30 straight ticks is one.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from .types import Cell, Drone, DroneState, SimState

BASE_ZONE_CELLS = 5.0  # ~100 m: the "base approach" bin of the location split
ASSET_ZONE_CELLS = 1.0
ON_PAD_CELLS = 0.5

Point = tuple[float, float]
Pair = tuple[str, str]


def closest_approach(p0: Point, p1: Point, q0: Point, q1: Point) -> tuple[float, float]:
    """Min distance between two points moving linearly over t in [0, 1], and its t."""
    rx, ry = p0[0] - q0[0], p0[1] - q0[1]
    vx = (p1[0] - p0[0]) - (q1[0] - q0[0])
    vy = (p1[1] - p0[1]) - (q1[1] - q0[1])
    vv = vx * vx + vy * vy
    t = 0.0 if vv < 1e-12 else max(0.0, min(1.0, -(rx * vx + ry * vy) / vv))
    return math.hypot(rx + vx * t, ry + vy * t), t


def is_airborne(drone: Drone, pads: list[Point]) -> bool:
    """Charging, grounded, or sitting idle on a pad counts as on the ground."""
    if drone.state in (DroneState.CHARGING, DroneState.GROUNDED):
        return False
    if drone.state == DroneState.IDLE:
        x, y = drone.pos[0], drone.pos[1]
        return min(math.hypot(x - px, y - py) for px, py in pads) > ON_PAD_CELLS
    return True


class SeparationTracker:
    """Counts separation events into SimState, at the threshold and at 0.5x / 2x."""

    def __init__(self, threshold: float, pads: list[Cell], assets: list[Cell]) -> None:
        self.threshold = threshold
        # Sensitivity: the conclusion should not hang on the choice of one cell.
        self.levels = (threshold, 0.5 * threshold, 2.0 * threshold)
        self.pads: list[Point] = [(float(c[0]), float(c[1])) for c in pads]
        self.assets: list[Point] = [(float(c[0]), float(c[1])) for c in assets]
        self._active: list[set[Pair]] = [set() for _ in self.levels]

    def observe(
        self,
        state: SimState,
        before: dict[str, Point],
        component: Callable[[str], int | None] | None = None,
    ) -> None:
        """Score this tick's motion. `component` maps a drone to its comms component."""
        live: list[tuple[str, Point, Point]] = []
        for drone_id in sorted(state.drones):
            drone = state.drones[drone_id]
            if drone_id in before and is_airborne(drone, self.pads):
                live.append((drone_id, before[drone_id], (drone.pos[0], drone.pos[1])))
        state.airborne_ticks += len(live)

        now: list[set[Pair]] = [set() for _ in self.levels]
        for i in range(len(live)):
            a, a0, a1 = live[i]
            for j in range(i + 1, len(live)):
                b, b0, b1 = live[j]
                dist, t = closest_approach(a0, a1, b0, b1)
                if dist < self.levels[2]:  # the loosest level bounds them all
                    self._score(state, (a, b), dist, t, (a0, a1, b0, b1), now, component)
                self._discrete(state, a0, a1, b0, b1)
        self._active = now

    def _score(
        self,
        state: SimState,
        pair: Pair,
        dist: float,
        t: float,
        seg: tuple[Point, Point, Point, Point],
        now: list[set[Pair]],
        component: Callable[[str], int | None] | None,
    ) -> None:
        for level, threshold in enumerate(self.levels):
            if dist >= threshold:
                continue
            now[level].add(pair)
            if level == 0:
                state.separation_pair_ticks += 1
            if pair in self._active[level]:
                continue  # the same encounter, still going
            if level == 1:
                state.separation_events_tight += 1
            elif level == 2:
                state.separation_events_loose += 1
            else:
                state.separation_events += 1
                a0, a1, b0, b1 = seg
                mid = (
                    (a0[0] + (a1[0] - a0[0]) * t + b0[0] + (b1[0] - b0[0]) * t) / 2,
                    (a0[1] + (a1[1] - a0[1]) * t + b0[1] + (b1[1] - b0[1]) * t) / 2,
                )
                state.separation_where[self._where(mid)] += 1
                if component is not None and component(pair[0]) != component(pair[1]):
                    # Different comms components: neither could see the other's
                    # reservations, so the table could not have helped.
                    state.separation_invisible += 1

    @staticmethod
    def _discrete(state: SimState, a0: Point, a1: Point, b0: Point, b1: Point) -> None:
        """Vertex and swap conflicts: the part a cell-level table addresses directly."""
        ca0, ca1 = _cell(a0), _cell(a1)
        cb0, cb1 = _cell(b0), _cell(b1)
        if ca1 == cb1:
            state.vertex_conflicts += 1
        elif ca0 == cb1 and cb0 == ca1:
            state.swap_conflicts += 1

    def _where(self, mid: Point) -> str:
        x, y = mid
        if min(math.hypot(x - px, y - py) for px, py in self.pads) <= BASE_ZONE_CELLS:
            return "base_zone"
        if any(math.hypot(x - ax, y - ay) <= ASSET_ZONE_CELLS for ax, ay in self.assets):
            return "asset"
        return "en_route"


def _cell(p: Point) -> tuple[int, int]:
    return int(round(p[0])), int(round(p[1]))
