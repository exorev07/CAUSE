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
from collections import deque
from collections.abc import Callable

from .types import Cell, Drone, DroneState, SimState

BASE_ZONE_CELLS = 5.0  # ~100 m: the "base approach" bin of the location split
ASSET_ZONE_CELLS = 1.0
ON_PAD_CELLS = 0.5

Point = tuple[float, float]
Point3 = tuple[float, float, float]  # x, y and height in cells
Pair = tuple[str, str]


def closest_approach(p0: Point, p1: Point, q0: Point, q1: Point) -> tuple[float, float]:
    """Min distance between two points moving linearly over t in [0, 1], and its t."""
    rx, ry = p0[0] - q0[0], p0[1] - q0[1]
    vx = (p1[0] - p0[0]) - (q1[0] - q0[0])
    vy = (p1[1] - p0[1]) - (q1[1] - q0[1])
    vv = vx * vx + vy * vy
    t = 0.0 if vv < 1e-12 else max(0.0, min(1.0, -(rx * vx + ry * vy) / vv))
    return math.hypot(rx + vx * t, ry + vy * t), t


def closest_approach_3d(
    p0: Point3, p1: Point3, q0: Point3, q1: Point3
) -> tuple[float, float]:
    """`closest_approach` with height (ADR 0016 §7): z is altitude in cells."""
    r = (p0[0] - q0[0], p0[1] - q0[1], p0[2] - q0[2])
    v = tuple((p1[k] - p0[k]) - (q1[k] - q0[k]) for k in range(3))
    vv = v[0] * v[0] + v[1] * v[1] + v[2] * v[2]
    rv = r[0] * v[0] + r[1] * v[1] + r[2] * v[2]
    t = 0.0 if vv < 1e-12 else max(0.0, min(1.0, -rv / vv))
    return math.hypot(r[0] + v[0] * t, r[1] + v[1] * t, r[2] + v[2] * t), t


def is_airborne(drone: Drone, pads: list[Point]) -> bool:
    """Charging, grounded, or sitting idle on a pad counts as on the ground."""
    if drone.state in (DroneState.CHARGING, DroneState.GROUNDED):
        return False
    if drone.state == DroneState.IDLE:
        x, y = drone.pos[0], drone.pos[1]
        return min(math.hypot(x - px, y - py) for px, py in pads) > ON_PAD_CELLS
    return True


RECENT_KEPT = 30


class SeparationTracker:
    """Counts separation events into SimState, at the threshold and at 0.5x / 2x."""

    def __init__(
        self, threshold: float, pads: list[Cell], assets: list[Cell], spacing: float = 0.0
    ) -> None:
        self.threshold = threshold
        # Sensitivity: the conclusion should not hang on the choice of one cell.
        self.levels = (threshold, 0.5 * threshold, 2.0 * threshold)
        self.pads: list[Point] = [(float(c[0]), float(c[1])) for c in pads]
        self.assets: list[Point] = [(float(c[0]), float(c[1])) for c in assets]
        self._active: list[set[Pair]] = [set() for _ in self.levels]
        # Cells between layers. 0 is a flat world: the exact 2D arithmetic of
        # ADR 0014, so every earlier count reproduces.
        self.spacing = spacing
        # (tick, x, y) of the latest events at the threshold, for the dashboard's
        # markers. Bounded, and never read by any metric.
        self.recent: deque[tuple[int, float, float]] = deque(maxlen=RECENT_KEPT)

    def observe(
        self,
        state: SimState,
        before: dict[str, Point3],
        component: Callable[[str], int | None] | None = None,
    ) -> None:
        """Score this tick's motion. `component` maps a drone to its comms component.

        `before` holds (x, y, height in cells) from before the movement step.
        """
        spacing = self.spacing
        live: list[tuple[str, tuple[float, ...], tuple[float, ...]]] = []
        for drone_id in sorted(state.drones):
            drone = state.drones[drone_id]
            if drone_id in before and is_airborne(drone, self.pads):
                b = before[drone_id]
                if spacing:
                    live.append((drone_id, b, (drone.pos[0], drone.pos[1], drone.alt * spacing)))
                else:
                    live.append((drone_id, (b[0], b[1]), (drone.pos[0], drone.pos[1])))
        state.airborne_ticks += len(live)
        approach = closest_approach_3d if spacing else closest_approach

        now: list[set[Pair]] = [set() for _ in self.levels]
        for i in range(len(live)):
            a, a0, a1 = live[i]
            for j in range(i + 1, len(live)):
                b, b0, b1 = live[j]
                dist, t = approach(a0, a1, b0, b1)  # type: ignore[arg-type]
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
                self.recent.append((state.tick, mid[0], mid[1]))
                if len(a0) == 3:
                    za = a0[2] + (a1[2] - a0[2]) * t  # type: ignore[misc]
                    zb = b0[2] + (b1[2] - b0[2]) * t  # type: ignore[misc]
                    if abs(za - zb) > 1e-6:
                        # Close despite different heights: one was climbing or
                        # descending through the other's layer.
                        state.separation_vertical += 1
                if component is not None and component(pair[0]) != component(pair[1]):
                    # Different comms components: neither could see the other's
                    # reservations, so the table could not have helped.
                    state.separation_invisible += 1

    def _discrete(self, state: SimState, a0: Point, a1: Point, b0: Point, b1: Point) -> None:
        """Vertex and swap conflicts: the part a cell-level table addresses directly."""
        s = self.spacing
        ca0, ca1 = _cell(a0, s), _cell(a1, s)
        cb0, cb1 = _cell(b0, s), _cell(b1, s)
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


def _cell(p: tuple[float, ...], spacing: float = 0.0) -> tuple[int, ...]:
    """The cell a point is in; with layers, its (x, y, layer) cell."""
    if spacing:
        return int(round(p[0])), int(round(p[1])), int(round(p[2] / spacing))
    return int(round(p[0])), int(round(p[1]))
