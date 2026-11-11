"""Translating manager commands into simulation mutations, and state into frames.

Commands are parsed here, validated against their payload model, and turned into
callables that the simulation applies at step 1 of its next tick. Nothing mutates
the world mid-tick: a run stays reproducible from (seed, command log), which is
what makes experiments replayable.

Frame building also lives here because it is the same concern in reverse -- the
boundary between the simulation's grid coordinates and the wire's lat/lon.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from .anomalies import raise_anomaly
from .assets import info_value
from .bidding.commitment import Commitment, NoCommitmentPolicy, PreemptPolicy
from .metrics import tick_row
from .schema import (
    PAYLOAD_MODELS,
    SCHEMA_VERSION,
    Ack,
    AckError,
    AssetFrame,
    AssetInfo,
    AwardFrame,
    BaseStationInfo,
    Bounds,
    Command,
    ConfigInfo,
    DroneFrame,
    EventFrame,
    GridInfo,
    InitFrame,
    MetricsFrame,
    NoFlyZoneFrame,
    SeparationFrame,
    ShockFrame,
    StateFrame,
    TaskFrame,
)
from .tasks import inject_region_priority
from .trust import maintenance_state
from .types import Event, EventKind, NoFlyZone, ShockRecord, SimState, TaskStatus

# Metres per degree of latitude. Cells are square in degrees, so this is a
# cell's north-south size; east-west it is ~7% shorter at Raipur's latitude.
M_PER_DEG = 111_320.0

if TYPE_CHECKING:
    from .sim import Simulation


# -- frame building -------------------------------------------------------


def build_init_frame(sim: Simulation) -> InitFrame:
    """Static, once-per-connection payload: the big data the client needs once."""
    grid = sim.grid
    config = sim.config

    return InitFrame(
        schema_version=SCHEMA_VERSION,
        sim_id=sim.metrics.run_id,
        config=ConfigInfo(
            tick_rate_hz=config.tick_rate_hz,
            broadcast_every=config.broadcast_every,
            n_drones=config.drones.count,
            grid=GridInfo(
                width=grid.width,
                height=grid.height,
                layers=grid.layers,
                origin=(config.grid.origin_lat, config.grid.origin_lon),
                cell_size_deg=config.grid.cell_size_deg,
                layer_spacing_m=(
                    config.altitude.layer_spacing_cells * config.grid.cell_size_deg * M_PER_DEG
                    if grid.layers > 1
                    else 0.0
                ),
            ),
            min_battery_to_bid=config.safety.min_battery_to_bid,
            return_to_base_battery=config.safety.return_to_base_battery,
            max_wind_speed=config.safety.max_wind_speed,
            trust_enabled=config.trust.update_trust,
            trust_alert_threshold=config.trust.alert_threshold,
            comms_enabled=config.comms.enabled,
        ),
        obstacles=grid.obstacle_cells(),
        base_stations=[
            BaseStationInfo(
                id=b.id,
                pos=grid.cell_to_latlon(b.cell),
                # Direct range only; relay carries contact further (ADR 0013).
                comms_range_m=config.comms.range_cells * config.grid.cell_size_deg * M_PER_DEG,
                slots=b.slots,
            )
            for b in sim.state.base_stations
        ],
        assets=[
            AssetInfo(
                id=a.id,
                type=a.type.value,
                pos=grid.cell_to_latlon(a.cell),
                criticality=round(a.criticality, 4),
                requires_close_inspection=a.requires_close_inspection,
            )
            for a in sim.state.assets.values()
        ],
    )


def build_state_frame(
    sim: Simulation,
    known_path_revs: dict[str, int] | None = None,
) -> StateFrame:
    """One tick of mutable state.

    `known_path_revs` is the client's cache: a drone's path is sent only when its
    `path_rev` has moved on. This is the one genuinely large per-tick field, so
    skipping it when unchanged is what keeps full frames affordable.
    """
    state = sim.state
    grid = sim.grid
    known = known_path_revs or {}

    topology = sim.topology
    reserving = sim.reserving()
    drones: list[DroneFrame] = []
    for drone in state.drones.values():
        send_path = known.get(drone.id) != drone.path_rev
        eta = None
        if drone.path_index < len(drone.path) and drone.speed > 0:
            eta = int(len(drone.path[drone.path_index :]) / drone.speed)

        drones.append(
            DroneFrame(
                id=drone.id,
                pos=grid.xy_to_latlon(drone.pos[0], drone.pos[1]),
                layer=drone.pos[2],
                alt=round(drone.alt, 3),
                state=drone.state.value,
                battery=round(drone.battery, 2),
                trust=round(drone.trust, 3),
                maintenance=maintenance_state(drone).value,
                in_contact=topology is None or topology.ground_knows(drone.id),
                speed=drone.speed,
                heading=round(drone.heading, 1),
                task_id=drone.current_task_id,
                bundle=list(drone.bundle),
                path_rev=drone.path_rev,
                # The whole route, so `path_index` (sent every tick) can trim the
                # client's cached copy as the drone flies it. An empty route is
                # sent as [], not None: None means "unchanged", and a cleared
                # route left the abandoned one drawn.
                path=[grid.cell_to_latlon(c) for c in drone.path] if send_path else None,
                path_index=drone.path_index,
                eta_ticks=eta,
                flight_time_s=round(drone.flight_time_s, 1),
                tasks_completed=drone.tasks_completed,
                reserved_cells=(
                    sorted({(c[0], c[1]) for c in sim.reservations.cells_of(drone.id)})
                    if reserving
                    else []
                ),
            )
        )

    row = tick_row(state, len(state.last_awards))
    # A manager-cancelled task is neither done nor missed.
    total_tasks = sum(1 for t in state.tasks.values() if t.status != TaskStatus.CANCELLED)
    completion = row["tasks_done"] / total_tasks if total_tasks else 0.0

    # Only live tasks are sent. Completed ones accumulate without bound over a
    # long run and the dashboard does not display them individually.
    live_tasks = [
        t
        for t in state.tasks.values()
        if t.status in (TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)
    ]

    return StateFrame(
        tick=state.tick,
        sim_time_s=round(state.tick / sim.config.tick_rate_hz, 2),
        paused=state.paused,
        speed=sim.speed_multiplier,
        drones=drones,
        assets=[
            AssetFrame(
                id=a.id,
                uncertainty=round(a.uncertainty, 4),
                info_value=round(info_value(a), 4),
                last_inspected_tick=a.last_inspected_tick,
            )
            for a in state.assets.values()
        ],
        tasks=[
            TaskFrame(
                id=t.id,
                asset_id=t.asset_id,
                pos=grid.cell_to_latlon(t.cell),
                status=t.status.value,
                assigned_drone_id=t.assigned_drone_id,
                info_value=round(t.info_value, 4),
                priority=t.priority,
                origin=t.origin,
                created_tick=t.created_tick,
            )
            for t in live_tasks
        ],
        no_fly_zones=[
            NoFlyZoneFrame(
                id=z.id,
                polygon=[grid.cell_to_latlon((x, y, 0)) for x, y in _hull(z.polygon_cells)],
                blocked_layers=z.blocked_layers,
                label=z.label,
            )
            for z in grid.no_fly_zones.values()
        ],
        awards=[
            AwardFrame(
                task_id=a.task_id,
                drone_id=a.drone_id,
                value=round(a.value, 5),
                components={k: round(v, 5) for k, v in a.components.items()},
                runner_up_drone_id=a.runner_up_drone_id,
                runner_up_value=round(a.runner_up_value, 5)
                if a.runner_up_value is not None
                else None,
            )
            for a in state.last_awards
        ],
        metrics=MetricsFrame(
            tasks_open=row["tasks_open"],
            tasks_assigned=row["tasks_assigned"],
            tasks_done=row["tasks_done"],
            tasks_failed=row["tasks_failed"],
            completion_rate=round(completion, 4),
            mean_uncertainty=row["mean_uncertainty"],
            mean_battery=row["mean_battery"],
            min_battery=row["min_battery"],
            drones_idle=row["drones_idle"],
            drones_grounded=row["drones_grounded"],
            load_gini=row["load_gini"],
            wind_speed=row["wind_speed"],
            anomalies_open=sum(1 for r in state.anomalies if r.resolved_tick is None),
        ),
        events=[
            EventFrame(tick=e.tick, kind=e.kind.value, text=e.text, severity=e.severity)
            for e in state.event_log
        ],
        commitment=sim.commitment_policy.name,
        shocks=[_shock_frame(s) for s in sim.shocks[-SHOCKS_SHOWN:]],
        separations=[
            SeparationFrame(tick=t, pos=grid.xy_to_latlon(x, y))
            for t, x, y in sim.separation.recent
            if state.tick - t <= SEPARATION_SHOWN_TICKS
        ],
    )


# Enough to compare a few shocks under different settings; older ones scroll off.
SHOCKS_SHOWN = 6

CANCEL_REFUSALS = {
    "not_found": "no such task",
    "not_live": "it is already finished",
    "verification_task": "it is a trust cross-check",
    "holder_out_of_contact": "its drone is out of contact",
}
# Long enough to notice a marker at 1x, short enough that old ones do not pile up.
SEPARATION_SHOWN_TICKS = 300


def _shock_frame(shock: ShockRecord) -> ShockFrame:
    """Recovery so far, read off the shock's own anomaly records."""
    # Per asset, as recovery.py counts it: several alerts on one asset are one answer.
    first: dict[str, int | None] = {}
    for record in shock.anomalies:
        first.setdefault(record.asset_id, record.resolved_tick)
    waits = [t - shock.tick for t in first.values() if t is not None]
    done = len(waits) == len(first)
    return ShockFrame(
        tick=shock.tick,
        commitment=shock.commitment,
        assets=len(first),
        answered=len(waits),
        mean_response_ticks=round(sum(waits) / len(waits), 1) if waits else None,
        clearance_ticks=max(waits) if done else None,
    )


def _hull(cells: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Corner outline of a cell set, for drawing.

    Zones are currently rectangular, so a bounding box is exact. A real polygon
    hull would be needed only if freehand zone drawing is added.
    """
    if not cells:
        return []
    xs = [c[0] for c in cells]
    ys = [c[1] for c in cells]
    x0, x1, y0, y1 = min(xs), max(xs) + 1, min(ys), max(ys) + 1
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


# -- command handling -----------------------------------------------------


def _cells_in_bounds(sim: Simulation, bounds: Bounds) -> list[tuple[int, int]]:
    """Grid cells covered by a lat/lon rectangle dragged on the map."""
    sw = sim.grid.latlon_to_cell(*bounds.sw)
    ne = sim.grid.latlon_to_cell(*bounds.ne)
    x0, x1 = sorted((sw[0], ne[0]))
    y0, y1 = sorted((sw[1], ne[1]))
    x0, x1 = max(0, x0), min(sim.grid.width - 1, x1)
    y0, y1 = max(0, y0), min(sim.grid.height - 1, y1)
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def handle(sim: Simulation, raw: dict[str, Any]) -> Ack:
    """Validate a command and queue it. Returns the ack to send back.

    Validation happens now (so the manager gets immediate feedback), but the
    mutation is deferred to the next tick boundary.
    """
    try:
        command = Command.model_validate(raw)
    except ValidationError as exc:
        return Ack(
            cmd_id=str(raw.get("cmd_id", "unknown")),
            ok=False,
            error=AckError(code="invalid_command", message=exc.errors()[0]["msg"]),
        )

    model = PAYLOAD_MODELS.get(command.action)
    if model is None:
        return Ack(
            cmd_id=command.cmd_id,
            ok=False,
            error=AckError(code="unknown_action", message=command.action),
        )

    try:
        payload = model.model_validate(command.payload)
    except ValidationError as exc:
        detail = exc.errors()[0]
        return Ack(
            cmd_id=command.cmd_id,
            ok=False,
            error=AckError(
                code="invalid_payload",
                message=f"{'.'.join(str(p) for p in detail['loc'])}: {detail['msg']}",
            ),
        )

    return _dispatch(sim, command.cmd_id, command.action, payload)


def _dispatch(sim: Simulation, cmd_id: str, action: str, payload: Any) -> Ack:
    match action:
        case "select_region" | "inject_stress":
            origin = "stress" if action == "inject_stress" else "manager"
            bounds = getattr(payload, "bounds", None)
            cells = (
                _cells_in_bounds(sim, bounds)
                if bounds is not None
                else [
                    (a.cell[0], a.cell[1]) for a in sim.state.assets.values()
                ]
            )
            if not cells:
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(code="empty_region", message="no cells in region"),
                )

            priority = payload.priority
            # Queued, not applied now: commands land at a tick boundary so the
            # run stays replayable.
            def apply(s: Simulation, cells=cells, priority=priority, origin=origin) -> None:
                inject_region_priority(
                    s.state, s.config.tasks, cells, priority, origin=origin
                )

            sim.queue_command(apply)
            affected = sum(
                1
                for a in sim.state.assets.values()
                if (a.cell[0], a.cell[1]) in set(cells)
            )
            return Ack(
                cmd_id=cmd_id,
                ok=True,
                result={"cells": len(cells), "assets_in_region": affected},
            )

        case "add_no_fly_zone":
            cells = _polygon_cells(sim, payload.polygon)
            if not cells:
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(code="empty_polygon", message="polygon covers no cells"),
                )
            # Monotonic counter, not len(no_fly_zones): two zones queued within
            # the same tick would otherwise be handed the same id.
            sim.next_zone_seq += 1
            zone_id = f"nfz-{sim.next_zone_seq}"

            def apply(s: Simulation, zone_id=zone_id, cells=cells, payload=payload) -> None:
                s.grid.add_no_fly_zone(
                    NoFlyZone(
                        id=zone_id,
                        polygon_cells=cells,
                        blocked_layers=(
                            payload.blocked_layers
                            if payload.blocked_layers is not None
                            else list(range(s.grid.layers))
                        ),
                        label=payload.label,
                        created_tick=s.state.tick,
                    )
                )

            sim.queue_command(apply)
            # Reserved immediately so a remove_no_fly_zone issued before the next
            # tick boundary still resolves. Commands apply in queue order, so the
            # remove lands after the add.
            sim.reserved_zone_ids.add(zone_id)
            return Ack(cmd_id=cmd_id, ok=True, result={"id": zone_id, "cells": len(cells)})

        case "remove_no_fly_zone":
            # A zone queued this tick is not in the grid yet but is still a valid
            # target, so accept either a live zone or a reserved id.
            known = payload.id in sim.grid.no_fly_zones or payload.id in sim.reserved_zone_ids
            if not known:
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(code="not_found", message=payload.id),
                )

            def apply(s: Simulation, zid=payload.id) -> None:
                s.grid.remove_no_fly_zone(zid)
                s.reserved_zone_ids.discard(zid)

            sim.queue_command(apply)
            sim.reserved_zone_ids.discard(payload.id)
            return Ack(cmd_id=cmd_id, ok=True, result={"id": payload.id})

        case "set_pause":
            # Applied at once, not queued: a paused sim does not tick, so a queued
            # pause would never drain. It used to be queued as well, and that copy
            # landed on the next tick -- the first tick of a "step" -- and re-paused
            # the sim, so stepping right after pausing advanced one tick, not n.
            # Pause changes when ticks happen, never what happens in them, so
            # applying it off the tick boundary costs replayability nothing.
            sim.state.paused = payload.paused
            return Ack(cmd_id=cmd_id, ok=True, result={"paused": payload.paused})

        case "step":
            was_paused = sim.state.paused
            sim.state.paused = False
            for _ in range(payload.ticks):
                sim.tick()
            sim.state.paused = was_paused
            return Ack(cmd_id=cmd_id, ok=True, result={"tick": sim.state.tick})

        case "set_speed":
            sim.speed_multiplier = payload.multiplier
            return Ack(cmd_id=cmd_id, ok=True, result={"multiplier": payload.multiplier})

        case "inject_anomalies":
            if payload.bounds is not None:
                region = set(_cells_in_bounds(sim, payload.bounds))
            else:
                w, h = sim.grid.width, sim.grid.height
                region = {(x, y) for x in range(w // 2) for y in range(h // 2)}
            # Taskable assets only: below `generation_threshold` criticality an asset
            # never generates a task (Finding 27), so its alert could never be
            # answered and the shock would never show a clearance. Same cut as
            # analyze.py's `_untaskable`. Sorted so the order never depends on dicts.
            threshold = sim.config.tasks.generation_threshold
            asset_ids = sorted(
                a.id
                for a in sim.state.assets.values()
                if (a.cell[0], a.cell[1]) in region and a.criticality >= threshold
            )
            if not asset_ids:
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(code="empty_region", message="no taskable assets in region"),
                )

            def apply(s: Simulation, asset_ids=asset_ids, magnitude=payload.magnitude) -> None:
                records = [
                    raise_anomaly(s.state, s.state.assets[a], magnitude) for a in asset_ids
                ]
                s.shocks.append(
                    ShockRecord(
                        tick=s.state.tick,
                        commitment=s.commitment_policy.name,
                        anomalies=records,
                    )
                )
                s.state.event_log.append(
                    Event(
                        tick=s.state.tick,
                        kind=EventKind.ANOMALY_DETECTED,
                        text=f"regional shock: {len(records)} assets alerted",
                        severity="critical",
                    )
                )

            sim.queue_command(apply)
            return Ack(cmd_id=cmd_id, ok=True, result={"assets": len(asset_ids)})

        case "set_commitment":
            preempt = payload.policy == "preempt"

            def apply(s: Simulation, preempt=preempt) -> None:
                s.commitment_policy = PreemptPolicy() if preempt else NoCommitmentPolicy()
                # Take effect now, not at the next decision up to 25 ticks away.
                s.commitment = Commitment(reserve=0, preempt=preempt)

            sim.queue_command(apply)
            return Ack(cmd_id=cmd_id, ok=True, result={"policy": payload.policy})

        case "cancel_task":
            reason = sim.cancellable(payload.task_id)
            if reason is not None:
                # The dashboard shows `message` as-is, so it has to read as a sentence.
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(
                        code=reason,
                        message=f"cannot cancel {payload.task_id}: {CANCEL_REFUSALS[reason]}",
                    ),
                )

            def apply(s: Simulation, task_id=payload.task_id) -> None:
                s.cancel_task(task_id)

            sim.queue_command(apply)
            return Ack(cmd_id=cmd_id, ok=True, result={"task_id": payload.task_id})

        case "set_task_priority":
            task = sim.state.tasks.get(payload.task_id)
            if task is None or task.status not in (
                TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS
            ):
                return Ack(
                    cmd_id=cmd_id,
                    ok=False,
                    error=AckError(
                        code="not_live",
                        message=f"cannot set {payload.task_id}: {CANCEL_REFUSALS['not_live']}",
                    ),
                )

            def apply(s: Simulation, task_id=payload.task_id, p=payload.priority) -> None:
                s.set_task_priority(task_id, p)

            sim.queue_command(apply)
            return Ack(
                cmd_id=cmd_id,
                ok=True,
                result={"task_id": payload.task_id, "priority": payload.priority},
            )

        case "reset":
            return Ack(
                cmd_id=cmd_id,
                ok=True,
                result={"seed": payload.seed, "pending": "handled by the server"},
            )

    return Ack(
        cmd_id=cmd_id, ok=False, error=AckError(code="unhandled", message=action)
    )


def _polygon_cells(sim: Simulation, polygon: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """Cells inside a drawn polygon's bounding box.

    A bounding box is exact for the rectangles the UI currently draws. True
    point-in-polygon testing is only needed if freehand drawing is added.
    """
    cells = [sim.grid.latlon_to_cell(lat, lon) for lat, lon in polygon]
    xs = [c[0] for c in cells]
    ys = [c[1] for c in cells]
    x0, x1 = max(0, min(xs)), min(sim.grid.width - 1, max(xs))
    y0, y1 = max(0, min(ys)), min(sim.grid.height - 1, max(ys))
    return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]


def state_summary(state: SimState) -> dict[str, Any]:
    """Small console-friendly snapshot. Handy when debugging the server."""
    return {
        "tick": state.tick,
        "drones": len(state.drones),
        "tasks": len(state.tasks),
        "paused": state.paused,
    }
