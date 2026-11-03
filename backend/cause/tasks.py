"""Task generation from information value, and manager region decomposition.

Tasks are not spawned by events. They appear when an asset's *belief gap* grows
past a threshold -- the active-sensing framing: the fleet pursues what it does not
know, rather than only reacting to alarms.

Manager region-select and stress injection are not separate code paths. Both call
`assets.inject_information()`, which raises uncertainty, and ordinary generation
picks the result up on the next tick. One mechanism handles sensor detections,
peer reports and human priority alike, exactly as Initial-Plan.md requires.
"""

from __future__ import annotations

from .assets import info_value, inject_information
from .config import TaskConfig
from .types import Asset, Event, EventKind, SimState, Task, TaskOrigin, TaskStatus


def _next_task_id(state: SimState) -> str:
    """Sequential ids from a counter on state, so runs reproduce from the seed."""
    task_id = f"task-{state.next_task_seq:05d}"
    state.next_task_seq += 1
    return task_id


def _has_live_task(state: SimState, asset_id: str) -> bool:
    """Whether this asset already has work outstanding.

    Prevents a high-uncertainty asset from spawning a new task every tick while a
    drone is already on its way.
    """
    return any(
        t.asset_id == asset_id
        and t.status in (TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)
        for t in state.tasks.values()
    )


def create_task(
    state: SimState,
    asset: Asset,
    config: TaskConfig,
    *,
    priority: int = 0,
    origin: TaskOrigin = "auto",
) -> Task:
    """Turn an asset's current belief gap into an auctionable task."""
    task = Task(
        id=_next_task_id(state),
        asset_id=asset.id,
        cell=asset.cell,
        info_value=info_value(asset),
        priority=priority,
        created_tick=state.tick,
        inspection_duration=config.inspection_duration,
        origin=origin,
        redundancy_required=asset.redundancy_required,
    )
    state.tasks[task.id] = task
    return task


def generate_tasks(state: SimState, config: TaskConfig) -> list[Task]:
    """Create tasks for every asset whose info value crossed the threshold."""
    created: list[Task] = []
    # One pass over the task table, not one per asset: it holds every task ever
    # created, so the per-asset scan was a fifth of a saturated tick. A task made
    # below is for its own asset only, so the set needs no update inside the loop.
    live = {
        t.asset_id
        for t in state.tasks.values()
        if t.status in (TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)
    }
    for asset in state.assets.values():
        if asset.id in live:
            continue

        # A manager-flagged asset always yields a task. The info-value threshold
        # is a heuristic for *autonomous* task generation; it must not be able to
        # veto explicit human intent. Without this bypass a low-criticality asset
        # flagged at priority 5 can still fall below the threshold
        # (criticality 0.28 x uncertainty 0.73 = 0.21 < 0.35) and be silently
        # ignored -- which is the same class of failure as the priority-multiplier
        # trap that additive injection was introduced to avoid.
        priority = state.pending_priority.pop(asset.id, 0)
        threshold = (
            config.generation_threshold
            if asset.generation_threshold is None
            else asset.generation_threshold
        )
        if priority == 0 and info_value(asset) < threshold:
            continue
        # A manager cancel holds off autonomous tasks for a while; a manager flag
        # is newer intent and overrides it. Empty in every experiment.
        if state.snoozed_until:
            if priority > 0:
                state.snoozed_until.pop(asset.id, None)
            elif state.snoozed_until.get(asset.id, -1) > state.tick:
                continue

        created.append(
            create_task(
                state,
                asset,
                config,
                priority=priority,
                origin="manager" if priority > 0 else "auto",
            )
        )

    if created:
        state.event_log.append(
            Event(
                tick=state.tick,
                kind=EventKind.TASK_CREATED,
                text=f"{len(created)} task(s) generated from belief uncertainty",
            )
        )
    return created


def expire_stale_tasks(state: SimState, config: TaskConfig) -> list[Task]:
    """Drop open tasks nobody has bid on for too long.

    They are not lost: the underlying asset keeps accruing uncertainty, so a task
    will be regenerated -- with a fresh, higher info_value. This keeps the open
    list from filling with unreachable or unattractive work.
    """
    expired: list[Task] = []
    for task in state.tasks.values():
        if task.status != TaskStatus.OPEN:
            continue
        if state.tick - task.created_tick < config.stale_after_ticks:
            continue
        task.status = TaskStatus.FAILED
        expired.append(task)
    return expired


def inject_region_priority(
    state: SimState,
    config: TaskConfig,
    cells: list[tuple[int, int]],
    priority: int,
    *,
    origin: TaskOrigin = "manager",
) -> list[Asset]:
    """Manager flagged a region: raise uncertainty for every asset inside it.

    Deliberately does NOT create tasks directly. It injects information and lets
    ordinary generation respond next tick, so human priority enters the system by
    the same door as a sensor reading. Additive injection is what makes this work
    on a just-inspected asset, where a multiplier would give priority x ~0 ~= 0.
    """
    priority = max(1, min(5, priority))
    magnitude = config.priority_injection[priority - 1]
    region = set(cells)

    # Every asset in the region is flagged, not only those whose uncertainty
    # moved. An asset already saturated at 1.0 cannot rise, and if only "moved"
    # assets carried the priority, a low-criticality one (info value below the
    # generation threshold forever) would be silently ignored -- the exact
    # failure the bypass in generate_tasks exists to prevent. Finding 26.
    touched: list[Asset] = []
    for asset in state.assets.values():
        if (asset.cell[0], asset.cell[1]) not in region:
            continue
        inject_information(asset, magnitude)
        touched.append(asset)

    if touched:
        kind = (
            EventKind.STRESS_INJECTED if origin == "stress" else EventKind.MANAGER_PRIORITY
        )
        state.event_log.append(
            Event(
                tick=state.tick,
                kind=kind,
                text=(
                    f"Priority {priority} injected over {len(touched)} asset(s); "
                    f"uncertainty +{magnitude:.2f}"
                ),
                severity="warning" if priority >= 4 else "info",
            )
        )

    # Record the priority so generated tasks inherit it on the next tick.
    for asset in touched:
        state.pending_priority[asset.id] = max(
            state.pending_priority.get(asset.id, 0), priority
        )

    return touched
