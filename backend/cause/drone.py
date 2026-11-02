"""Drone state machine, movement and battery.

State transitions live here; the tick loop in `sim.py` calls these in order. The
drone is deliberately passive about *what* to do -- task choice belongs to the
auction, route choice to the planner. This module only executes.

    IDLE ──award──► MOVING ──arrive──► INSPECTING ──done──► IDLE
      │                │                                     │
      └────────────────┴──── low battery / severe weather ────┘
                                        │
                                   RETURNING ──arrive──► CHARGING ──full──► IDLE
                                        │
                                   (battery 0) ──► GROUNDED
"""

from __future__ import annotations

import math

from .config import DroneConfig
from .types import Cell, Drone, DroneState


def drain_rate(drone: Drone, config: DroneConfig) -> float:
    """Battery drain per tick for this drone's current activity."""
    match drone.state:
        case DroneState.MOVING | DroneState.RETURNING:
            return config.drain_move
        case DroneState.INSPECTING:
            return config.drain_inspect
        case DroneState.CHARGING | DroneState.GROUNDED:
            return 0.0
        case _:
            # A repositioning drone flies, so it pays to fly: anything less would
            # make repositioning look cheaper than it is.
            return config.drain_move if is_repositioning(drone) else config.drain_idle


def is_repositioning(drone: Drone) -> bool:
    """An idle drone flying to a staging cell. Still IDLE, still biddable."""
    return drone.state == DroneState.IDLE and drone.staging is not None


def advance(
    drone: Drone, dt: float, config: DroneConfig, ticks_per_layer: float = 0.0
) -> bool:
    """Move the drone along its path. Returns True on arrival at the final cell.

    Positions are continuous so the dashboard gets smooth motion, while planning
    stays on discrete cells. The drone walks toward the next waypoint at `speed`,
    consuming waypoints as it reaches them. A waypoint on another layer is
    reached by changing altitude first, `ticks_per_layer` per layer, then
    flying level: the timing `planner.route_slots` and the timed search assume.
    """
    repositioning = is_repositioning(drone)
    if drone.state not in (DroneState.MOVING, DroneState.RETURNING) and not repositioning:
        return False
    if drone.path_index >= len(drone.path):
        return True

    remaining = drone.speed * dt
    x, y, layer = drone.pos

    while remaining > 0.0 and drone.path_index < len(drone.path):
        target = drone.path[drone.path_index]
        if is_wait(drone, drone.path_index):
            # Hover for one tick of the time budget, then move on. The schedule
            # the reservation was made against (planner.route_slots) assumes this.
            if drone.wait_left <= 0.0:
                drone.wait_left = 1.0
            used = min(remaining / drone.speed, drone.wait_left)
            drone.wait_left -= used
            remaining -= used * drone.speed
            if drone.wait_left <= 1e-9:
                drone.wait_left = 0.0
                drone.path_index += 1
            continue
        tx, ty, tlayer = float(target[0]), float(target[1]), target[2]
        if drone.alt != tlayer:
            # Climb or descend in place. The time budget is in cells, so a layer
            # costs ticks_per_layer ticks' worth of it.
            gap = tlayer - drone.alt
            need = abs(gap) * ticks_per_layer * drone.speed
            used = min(need, remaining)
            if gap > 0:
                drone.climb_ticks += used / drone.speed
            if used >= need:
                drone.alt = float(tlayer)
                layer = tlayer
            else:
                drone.alt += gap * used / need
            remaining -= used
            if remaining <= 0.0:
                break
        dx, dy = tx - x, ty - y
        distance = math.hypot(dx, dy)

        if distance < 1e-9:
            x, y, layer = tx, ty, tlayer
            drone.path_index += 1
            continue

        if distance <= remaining:
            x, y, layer = tx, ty, tlayer
            remaining -= distance
            drone.distance_travelled += distance
            if repositioning:
                drone.reposition_distance += distance
            drone.path_index += 1
        else:
            step = remaining / distance
            x += dx * step
            y += dy * step
            drone.distance_travelled += remaining
            if repositioning:
                drone.reposition_distance += remaining
            remaining = 0.0

        # Compass bearing. Grid y grows northwards (latitude = origin + y), so
        # north is +dy; atan2(dx, -dy) was the screen convention and showed
        # every heading mirrored north-south.
        drone.heading = (math.degrees(math.atan2(dx, dy))) % 360.0

    drone.pos = (x, y, layer)
    return drone.path_index >= len(drone.path)


def is_wait(drone: Drone, index: int) -> bool:
    """Whether waypoint `index` is a hover: it repeats the waypoint before it.

    For the first waypoint, "before it" is the cell the path was planned from. A
    plain A* route never repeats a cell, so this is only ever true on reserved
    routes.
    """
    previous = drone.path[index - 1] if index > 0 else drone.path_origin
    return drone.path[index] == previous


def remaining_flight(drone: Drone) -> float:
    """Cells of level flight left on the current route.

    What a bundle bid queues behind (ADR 0017 §2). Horizontal only and blind to
    reservation hovers, so slightly early with altitude or reservations on;
    bundles are evaluated flat.
    """
    x, y = drone.pos[0], drone.pos[1]
    total = 0.0
    for c in drone.path[drone.path_index:]:
        total += math.hypot(c[0] - x, c[1] - y)
        x, y = c[0], c[1]
    return total


def previous_waypoint(drone: Drone) -> Cell | None:
    """The waypoint before the current one: what `is_wait` compares against."""
    i = drone.path_index
    return drone.path[i - 1] if i > 0 else drone.path_origin


def apply_battery(drone: Drone, dt: float, config: DroneConfig) -> None:
    """Drain or recharge, and ground the drone if it runs flat.

    GROUNDED is terminal within a run and counts as a failure in the metrics. The
    safety floor exists to make it rare -- if it happens often, either the floor
    thresholds or the bid formula need tuning.
    """
    if drone.state == DroneState.GROUNDED:
        return

    if drone.state == DroneState.CHARGING:
        drone.battery = min(100.0, drone.battery + config.charge_rate * dt)
        return

    used = drain_rate(drone, config) * dt
    if drone.climb_ticks:
        # Climbing time was billed at the level rate above; top it up to drain_climb.
        used += (config.drain_climb - config.drain_move) * drone.climb_ticks
        drone.climb_ticks = 0.0
    drone.battery = max(0.0, drone.battery - used)
    drone.energy_used += used
    drone.flight_time_s += dt

    if drone.battery <= 0.0:
        drone.state = DroneState.GROUNDED
        drone.path = []
        drone.path_index = 0
        drone.current_task_id = None
        drone.staging = None
        drone.bundle.clear()


def assign_path(drone: Drone, path: list[tuple[int, int, int]]) -> None:
    """Give the drone a new route. Bumps path_rev so the client refreshes it."""
    drone.path = list(path)
    drone.path_index = 0
    drone.path_rev += 1
    drone.wait_left = 0.0
    drone.path_origin = drone.cell  # every caller plans from drone.cell, then assigns


def clear_task(drone: Drone) -> None:
    """Release the drone's current commitment without changing its state."""
    drone.current_task_id = None
    drone.staging = None
    drone.bundle.clear()
    drone.path = []
    drone.path_index = 0
    drone.inspect_ticks_left = 0


def start_reposition(drone: Drone, staging: Cell, path: list[Cell]) -> None:
    """Send an idle drone toward a staging cell. It stays IDLE throughout."""
    drone.staging = staging
    assign_path(drone, path)


def stop_reposition(drone: Drone) -> None:
    """Hold where it is. A no-op for a drone that is not repositioning."""
    if drone.staging is None:
        return
    drone.staging = None
    drone.path = []
    drone.path_index = 0
    drone.path_rev += 1  # or the dashboard keeps drawing the abandoned route


def begin_inspection(drone: Drone, duration: int) -> None:
    drone.state = DroneState.INSPECTING
    drone.inspect_ticks_left = duration


def is_at(drone: Drone, cell: tuple[int, int, int], tolerance: float = 0.75) -> bool:
    """Whether the drone is close enough to a cell to act on it.

    Altitude counts: a drone cruising over its asset, or over its pad, has not
    arrived until it is down on the cell's layer.
    """
    if abs(drone.alt - cell[2]) > 1e-6:
        return False
    return math.hypot(drone.pos[0] - cell[0], drone.pos[1] - cell[1]) <= tolerance
