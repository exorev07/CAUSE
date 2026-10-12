"""The simulation: owns SimState and advances it one tick at a time.

Tick order is deliberate and documented in docs/architecture.md. Two orderings are
load-bearing:

1. The safety floor is evaluated BEFORE any policy call, so a learned policy can
   never be consulted about -- and therefore never learn to prefer -- a forbidden
   bid. The guarantee is structural, not procedural.

2. Queued commands apply only at step 1, so a run is reproducible from
   (seed, command log). That is what makes experiments replayable.

Run headless:
    python -m cause.sim --ticks 2000 --seed 42
"""

from __future__ import annotations

import argparse
from collections import deque
from pathlib import Path

import numpy as np

from . import anomalies as anomalies_mod
from . import assets as assets_mod
from . import drone as drone_mod
from . import staging as staging_mod
from . import tasks as tasks_mod
from . import trust as trust_mod
from .bidding import auction
from .bidding.arbitrary import ArbitraryBidPolicy
from .bidding.commitment import (
    NO_COMMITMENT,
    Commitment,
    CommitmentContext,
    CommitmentPolicy,
    EnergySwitchPolicy,
    NoCommitmentPolicy,
    PreemptPolicy,
    PreemptReservePolicy,
)
from .bidding.fixed import FixedFormulaBidPolicy, NearestTaskBidPolicy, UrgencyBidPolicy
from .bidding.idle import (
    AnticipateIdlePolicy,
    FleetEnergy,
    HoldIdlePolicy,
    IdleAction,
    IdleContext,
    IdlePolicy,
)
from .bidding.policy import BidContext, BidPolicy, Observation, PeerSnapshot, TaskView
from .bidding.safety import SafetyFloor
from .config import SimConfig
from .grid import Grid, ReservationTable
from .metrics import MetricsLogger
from .planner import PathPlanner
from .types import (
    Award,
    BaseStation,
    Bid,
    Drone,
    DroneState,
    Event,
    EventKind,
    SimState,
    Task,
    TaskStatus,
    WeatherState,
)
from .weather import WeatherModel

# Baselines, weakest first. "arbitrary" is the no-coordination floor,
# "nearest" strips the bid formula down to proximity, "fixed" is the tuned
# hand-crafted formula the RL policy (Step 7) must beat. See docs/roadmap.md.
POLICIES: dict[str, type] = {
    "arbitrary": ArbitraryBidPolicy,
    "nearest": NearestTaskBidPolicy,
    "fixed": FixedFormulaBidPolicy,
    # Nearest plus excess value: the scoring baseline for ADR 0011.
    "urgency": UrgencyBidPolicy,
}


# What idle drones do while they wait (ADR 0009). "hold" is the default and is
# exactly the behaviour every pre-ADR-0009 result was recorded with.
IDLE_POLICIES: dict[str, type] = {
    "hold": HoldIdlePolicy,
    "anticipate": AnticipateIdlePolicy,
}

# How firmly the fleet commits to routine work (ADR 0011). "none" is the
# default and the behaviour of every result recorded before it.
COMMITMENT_POLICIES: dict[str, type] = {
    "none": NoCommitmentPolicy,
    "preempt": PreemptPolicy,
    "preempt_reserve": PreemptReservePolicy,
    "energy_switch": EnergySwitchPolicy,
}

# Window over which the fleet's drain rate is measured for idle decisions.
DRAIN_WINDOW_TICKS = 100


def split_policy_spec(spec: str) -> tuple[str, str, str]:
    """"urgency+anticipate+preempt" -> ("urgency", "anticipate", "preempt").

    The first part is the bid policy; any further part names an idle or a
    commitment policy (the registries share no names). Omitted parts take their
    defaults, so a bare name is reported exactly as every earlier run was.
    """
    bid, *rest = spec.split("+")
    if bid not in POLICIES:
        raise KeyError(f"unknown bid policy {bid!r}; known: {sorted(POLICIES)}")
    idle, commitment = "hold", "none"
    for part in rest:
        if part in IDLE_POLICIES:
            idle = part
        elif part in COMMITMENT_POLICIES:
            commitment = part
        else:
            known = sorted(IDLE_POLICIES) + sorted(COMMITMENT_POLICIES)
            raise KeyError(f"unknown idle or commitment policy {part!r}; known: {known}")
    return bid, idle, commitment


def policy_label(
    bid: BidPolicy, idle: IdlePolicy, commitment: CommitmentPolicy | None = None
) -> str:
    """Inverse of `split_policy_spec`: the name a run is reported under."""
    parts = [bid.name]
    if idle.name != "hold":
        parts.append(idle.name)
    if commitment is not None and commitment.name != "none":
        parts.append(commitment.name)
    return "+".join(parts)


def build_idle_policy(name: str, config: SimConfig) -> IdlePolicy:
    return IDLE_POLICIES[name]()


def build_commitment_policy(name: str, config: SimConfig) -> CommitmentPolicy:
    return COMMITMENT_POLICIES[name]()


def build_policy(name: str, config: SimConfig) -> BidPolicy:
    """Construct a policy by name.

    One construction path shared by the CLI and the experiment harness, so a
    policy that needs constructor arguments cannot be built correctly in one and
    incorrectly in the other.
    """
    policy_cls = POLICIES[name]
    if policy_cls is FixedFormulaBidPolicy:
        return policy_cls(config.weights)
    if policy_cls is UrgencyBidPolicy:
        return policy_cls(config.tasks.generation_threshold)
    return policy_cls()


def build_observation(state: SimState, drone: Drone, grid_revision: int) -> Observation:
    """What this drone is allowed to know right now.

    THE COMMS SEAM (Step 6). Today every drone sees every peer and exact fleet
    aggregates. Adding range limits and dropout means filtering `peers` and
    degrading the aggregates *here* -- no policy, auction or sim code changes.
    """
    peers: list[PeerSnapshot] = []
    for other in state.drones.values():
        if other.id == drone.id or other.state == DroneState.GROUNDED:
            continue
        # Step 6: skip peers outside drone.comms_range, or drop probabilistically.
        committed = None
        if other.current_task_id is not None:
            task = state.tasks.get(other.current_task_id)
            committed = task.cell if task else None
        peers.append(
            PeerSnapshot(
                drone_id=other.id,
                pos=other.pos,
                state=other.state,
                battery=other.battery,
                committed_task_cell=committed,
            )
        )

    live = [d for d in state.drones.values() if d.state != DroneState.GROUNDED]
    fleet_mean_battery = float(np.mean([d.battery for d in live])) if live else 0.0
    open_count = sum(1 for t in state.tasks.values() if t.status == TaskStatus.OPEN)

    return Observation(
        tick=state.tick,
        self_id=drone.id,
        self_pos=drone.pos,
        self_battery=drone.battery,
        self_trust=drone.trust,
        self_state=drone.state,
        self_bundle_size=len(drone.bundle),
        home_base=drone.home_base,
        peers=peers,
        open_task_count=open_count,
        fleet_mean_battery=fleet_mean_battery,
        grid_revision=grid_revision,
        wind_speed=state.weather.wind_speed,
    )


def task_view(task: Task) -> TaskView:
    """Narrow a Task to what a bidder is told in the broadcast."""
    return TaskView(
        task_id=task.id,
        cell=task.cell,
        info_value=task.info_value,
        priority=task.priority,
        requires_close_inspection=False,
        created_tick=task.created_tick,
        redundancy_required=task.redundancy_required,
    )


class Simulation:
    """Owns the world and advances it. Pure logic -- no I/O, no asyncio."""

    def __init__(
        self,
        config: SimConfig | None = None,
        policy: BidPolicy | None = None,
        metrics: MetricsLogger | None = None,
        idle_policy: IdlePolicy | None = None,
        commitment_policy: CommitmentPolicy | None = None,
    ) -> None:
        self.config = config or SimConfig()
        self.rng = np.random.default_rng(self.config.seed)

        self.grid = Grid(self.config.grid)
        self._scatter_obstacles()

        self.reservations = ReservationTable()
        self.planner = PathPlanner(self.grid, self.reservations)
        self.safety = SafetyFloor(self.config.safety, self.config.drones)
        # Below this an idle drone cannot afford a typical sortie (half the map
        # plus an inspection), so it docks instead of waiting. See _step_battery.
        self.dock_battery = self.config.safety.return_to_base_battery + self.safety.sortie_energy(
            self.config.grid.width / 2, self.config.tasks.inspection_duration
        )
        self.policy: BidPolicy = policy or FixedFormulaBidPolicy(self.config.weights)
        self.idle_policy: IdlePolicy = idle_policy or HoldIdlePolicy()
        self.commitment_policy: CommitmentPolicy = commitment_policy or NoCommitmentPolicy()
        self.commitment: Commitment = NO_COMMITMENT
        self.metrics = metrics or MetricsLogger()

        # Trust's own streams (ADR 0012). Who inspects what depends on the policy,
        # so sensing draws must never touch self.rng. Creating a generator draws
        # nothing, so these cost the main stream nothing when trust is off.
        seed = self.config.seed
        if self.config.trust.sensing not in ("binary", "reading"):
            # A typo must not quietly run binary sensing (cf. scenario overrides).
            raise ValueError(f"unknown trust.sensing {self.config.trust.sensing!r}")
        self.defect_rng = np.random.default_rng([seed, 7])
        self.sense_rng = np.random.default_rng([seed, 11])

        self.weather = WeatherModel(
            self.config.weather,
            self.rng,
            severe_threshold=self.config.safety.max_wind_speed,
        )

        base_stations = self._make_base_stations()
        self.state = SimState(
            tick=0,
            drones=self._make_drones(base_stations),
            assets=assets_mod.generate_assets(
                self.rng, self.grid, self.config.assets, self.config.grid
            ),
            tasks={},
            base_stations=base_stations,
            weather=WeatherState(wind_speed=self.config.weather.base_wind),
            event_log=deque(maxlen=self.config.event_log_size),
        )

        self._schedule_faults()

        # Commands land here and are drained at step 1 of the next tick, never
        # applied mid-tick -- that is what keeps a run replayable.
        self._pending: list = []
        self._awards_last_tick: list[Award] = []

        # Idle-decision bookkeeping (ADR 0009). Derived from the run itself, so
        # a run still reproduces from its seed.
        self._idle_last_tick: set[str] = set()
        self._last_recall_tick: int = 0
        self._fleet_energy_history: deque[float] = deque(maxlen=DRAIN_WINDOW_TICKS + 1)
        self._recharge_ticks: deque[int] = deque()

        # Live-dashboard bookkeeping, not simulation state.
        self.speed_multiplier: float = 1.0
        # Monotonic so ids stay unique even for zones queued in the same tick.
        self.next_zone_seq: int = 0
        # Ids handed out but not yet applied to the grid, so a remove issued
        # before the next tick boundary can still find its target.
        self.reserved_zone_ids: set[str] = set()

    # -- setup ------------------------------------------------------------

    def _schedule_faults(self) -> None:
        """Pick which drones will fail and when, from a stream of their own."""
        cfg = self.config.trust
        if cfg.faulty_drones <= 0:
            return
        rng = np.random.default_rng([self.config.seed, 13])
        ids = sorted(self.state.drones)
        chosen = rng.choice(len(ids), size=min(cfg.faulty_drones, len(ids)), replace=False)
        for index in sorted(int(i) for i in chosen):
            onset = int(rng.integers(cfg.fault_onset_min, cfg.fault_onset_max + 1))
            self.state.fault_onsets[ids[index]] = onset

    def _scatter_obstacles(self) -> None:
        """Place building blocks so A* has something to route around."""
        g = self.config.grid
        count = max(4, (g.width * g.height) // 2500)
        for _ in range(count):
            w = int(self.rng.integers(4, 14))
            h = int(self.rng.integers(4, 14))
            x = int(self.rng.integers(1, max(2, g.width - w - 1)))
            y = int(self.rng.integers(1, max(2, g.height - h - 1)))
            self.grid.add_obstacle_rect(x, y, x + w, y + h)

    def _make_base_stations(self) -> list[BaseStation]:
        g = self.config.grid
        spots = [
            (g.width // 4, g.height // 2, 0),
            (3 * g.width // 4, g.height // 2, 0),
        ][: self.config.base_station_count]
        out: list[BaseStation] = []
        for i, cell in enumerate(spots):
            cell = self._nearest_free(cell)
            out.append(BaseStation(id=f"base-{i + 1}", cell=cell, slots=8))
        return out

    def _nearest_free(self, cell: tuple[int, int, int]) -> tuple[int, int, int]:
        """Walk outward until a free cell is found. Bases must not sit in walls."""
        if self.grid.is_free(cell):
            return cell
        x, y, layer = cell
        for radius in range(1, 40):
            for dx in range(-radius, radius + 1):
                for dy in (-radius, radius):
                    for cx, cy in ((x + dx, y + dy), (x + dy, y + dx)):
                        candidate = (cx, cy, layer)
                        if self.grid.in_bounds(candidate) and self.grid.is_free(candidate):
                            return candidate
        return cell

    def _make_drones(self, base_stations: list[BaseStation]) -> dict[str, Drone]:
        drones: dict[str, Drone] = {}
        for i in range(self.config.drones.count):
            base = base_stations[i % len(base_stations)]
            drone_id = f"d-{i:02d}"
            drones[drone_id] = Drone(
                id=drone_id,
                pos=(float(base.cell[0]), float(base.cell[1]), 0),
                home_base=base.cell,
                state=DroneState.IDLE,
                battery=self.config.drones.battery_capacity,
                speed=self.config.drones.speed,
                comms_range=self.config.drones.comms_range_cells,
            )
        return drones

    # -- commands ---------------------------------------------------------

    def queue_command(self, command) -> None:
        """Accept a manager command for application at the next tick boundary."""
        self._pending.append(command)

    # -- the tick loop ----------------------------------------------------

    def tick(self) -> None:
        """Advance the world one step. The order here is the architecture."""
        if self.state.paused:
            return

        self.state.tick += 1
        dt = self.config.dt

        self._step_environment(dt)          # 1
        self._step_task_generation()        # 2
        self._step_commitment()             # 2b
        awards = self._step_auction()       # 3
        self._step_preempt()                # 3b
        self._step_replan()                 # 4
        self._step_idle()                   # 4b
        self._step_movement(dt)             # 5
        self._step_execution()              # 6
        self._step_battery(dt)              # 7
        self.metrics.log_tick(self.state, len(awards))  # 8
        # 9 (broadcast) is the server's job, not the simulation's.

    def _step_environment(self, dt: float) -> None:
        self._apply_pending_commands()
        self.state.weather = self.weather.step(self.state.tick)
        for asset in self.state.assets.values():
            assets_mod.grow_uncertainty(asset, dt)
        anomalies_mod.spawn(self.state, self.rng, self.config.anomalies)
        trust_mod.spawn_defect(self.state, self.defect_rng, self.config.trust)
        self._step_drone_health()

    def _step_drone_health(self) -> None:
        """Faults begin; serviced drones come back healthy and trusted."""
        tick = self.state.tick
        for drone_id, onset in self.state.fault_onsets.items():
            if onset == tick:
                self.state.drones[drone_id].faulty_since = tick
        for drone in self.state.drones.values():
            if drone.in_service_until is not None and tick >= drone.in_service_until:
                drone.in_service_until = None
                drone.faulty_since = None
                drone.trust = 1.0

    def _apply_pending_commands(self) -> None:
        pending, self._pending = self._pending, []
        for command in pending:
            command(self)  # commands are callables; see commands.py (Step 3)

    def _step_task_generation(self) -> None:
        tasks_mod.generate_tasks(self.state, self.config.tasks)
        tasks_mod.expire_stale_tasks(self.state, self.config.tasks)

    def _step_auction(self) -> list[Award]:
        """Collect bids and award tasks.

        The ordering inside the inner loop is the architectural claim:
        floor -> planner -> policy. A* is skipped for floor-rejected candidates,
        which is both correct and the fast path.
        """
        open_tasks = [t for t in self.state.tasks.values() if t.status == TaskStatus.OPEN]
        if not open_tasks:
            self._awards_last_tick = []
            self.state.last_awards = []
            return []

        candidates = [
            d
            for d in self.state.drones.values()
            if d.is_available_to_bid() and d.current_task_id is None
        ]
        if not candidates:
            self._awards_last_tick = []
            self.state.last_awards = []
            return []

        bids: list[Bid] = []
        leave_charger = self.config.drones.min_battery_to_leave_charger
        for drone in candidates:
            obs = build_observation(self.state, drone, self.grid.revision)
            topping_up = drone.state == DroneState.CHARGING and drone.battery < leave_charger
            if drone.in_service_until is not None:
                continue  # withdrawn for servicing (ADR 0012)
            for task in open_tasks:
                if drone.id in task.exclude_drones:
                    continue  # a cross-check needs an independent inspector
                # Charging discipline: a drone still topping up bids on urgent
                # work only. Operational, not a policy choice, so it sits here
                # with the floor rather than behind any seam (Finding 19).
                if topping_up and not self._is_urgent(task):
                    continue
                view = task_view(task)

                # THE FLOOR, FIRST. The policy is never asked about a bid this
                # rejects, so it cannot learn to override it.
                verdict = self.safety.check(obs, view)
                if not verdict.allowed:
                    continue

                path = self.planner.plan(drone.cell, task.cell)
                if path is None:
                    continue

                # Second half of the floor, once the route is priced. Still
                # before the policy, so the ordering guarantee is unchanged.
                energy = self.safety.sortie_energy(path.cost, task.inspection_duration)
                if not self.safety.check_sortie(drone.battery, energy).allowed:
                    continue

                ctx = BidContext(
                    observation=obs,
                    task=view,
                    path_cost=path.cost,
                    path_length=len(path.cells),
                    reachable=True,
                    sortie_energy=energy,
                )
                value, components = self.policy.score(ctx)
                if not np.isfinite(value):
                    continue
                bids.append(
                    Bid(
                        drone_id=drone.id,
                        task_id=task.id,
                        value=value,
                        components=components,
                        path_cost=path.cost,
                    )
                )

        awards = auction.resolve(bids)
        for award in awards:
            self._assign(award)

        self._awards_last_tick = awards
        self.state.last_awards = awards
        return awards

    def _assign(self, award: Award) -> None:
        drone = self.state.drones[award.drone_id]
        task = self.state.tasks[award.task_id]

        # The reserve (ADR 0011): routine work may not take the last free
        # drones. The task stays open for the next round; urgent work is exempt.
        reserve = self.commitment.reserve
        if reserve and not self._is_urgent(task):
            free = sum(
                1
                for d in self.state.drones.values()
                if d.state == DroneState.IDLE and d.current_task_id is None
            )
            if free - 1 < reserve:
                return

        path = self.planner.plan(drone.cell, task.cell)
        if path is None:
            # The world changed between bidding and assignment. Leave it open.
            return

        task.status = TaskStatus.ASSIGNED
        task.assigned_drone_id = drone.id
        task.assigned_tick = self.state.tick

        drone.staging = None  # a repositioning drone drops it the moment it wins
        drone.current_task_id = task.id
        drone.bundle = [task.id]
        drone.state = DroneState.MOVING
        drone.grid_rev_seen = self.grid.revision
        drone_mod.assign_path(drone, path.cells)

    def _is_urgent(self, task: Task) -> bool:
        return anomalies_mod.is_open(self.state, task.asset_id)

    def _step_commitment(self) -> None:
        """Re-decide the fleet's commitment settings (ADR 0011)."""
        window = self.config.commitment.recharge_window
        while self._recharge_ticks and self._recharge_ticks[0] <= self.state.tick - window:
            self._recharge_ticks.popleft()
        if self.state.tick % self.config.commitment.decision_every != 1:
            return  # tick 1 is the first decision, then every decision_every
        open_tasks = [t for t in self.state.tasks.values() if t.status == TaskStatus.OPEN]
        ctx = CommitmentContext(
            tick=self.state.tick,
            fleet=self._fleet_energy(),
            open_tasks=len(open_tasks),
            open_urgent=sum(1 for t in open_tasks if self._is_urgent(t)),
            idle_drones=sum(
                1
                for d in self.state.drones.values()
                if d.state == DroneState.IDLE and d.current_task_id is None
            ),
            recharges_recent=len(self._recharge_ticks),
        )
        self.commitment = self.commitment_policy.decide(ctx)

    def _step_preempt(self) -> None:
        """Pull a drone off routine work for an urgent task nobody idle took.

        Runs after the auction, so idle drones always get the first chance. The
        sortie floor is checked before the drone is taken, exactly as for a bid.
        """
        if not self.commitment.preempt:
            return
        for task in list(self.state.tasks.values()):
            if task.status != TaskStatus.OPEN or not self._is_urgent(task):
                continue
            best: Drone | None = None
            best_cost = 0.0
            for drone in self.state.drones.values():
                if drone.state != DroneState.MOVING or drone.current_task_id is None:
                    continue
                current = self.state.tasks.get(drone.current_task_id)
                if current is None or self._is_urgent(current):
                    continue  # never drop urgent work for other urgent work
                path = self.planner.plan(drone.cell, task.cell)
                if path is None:
                    continue
                energy = self.safety.sortie_energy(path.cost, task.inspection_duration)
                if not self.safety.check_sortie(drone.battery, energy).allowed:
                    continue
                if best is None or path.cost < best_cost:
                    best, best_cost = drone, path.cost
            if best is None:
                continue
            self._abandon(best, f"preempted for urgent {task.id}")
            self._assign(Award(task_id=task.id, drone_id=best.id, value=0.0,
                               components={"preempted": 1.0}))
            self.state.preemptions += 1

    def _step_replan(self) -> None:
        """Replan anyone whose map is stale -- the no-fly-zone response path."""
        for drone in self.state.drones.values():
            repositioning = drone_mod.is_repositioning(drone)
            if drone.state not in (DroneState.MOVING, DroneState.RETURNING) and not repositioning:
                continue
            if drone.grid_rev_seen == self.grid.revision:
                continue

            drone.grid_rev_seen = self.grid.revision
            target = self._target_cell(drone)
            if target is None:
                continue

            path = self.planner.plan(drone.cell, target)
            if path is None and repositioning:
                drone_mod.stop_reposition(drone)  # nothing to abandon; wait here
                continue
            if path is None:
                # Goal became unreachable: release the task for re-auction.
                self._abandon(drone, "unreachable after map change")
                continue
            drone_mod.assign_path(drone, path.cells)

    def _target_cell(self, drone: Drone) -> tuple[int, int, int] | None:
        if drone.state == DroneState.RETURNING:
            return drone.home_base
        if drone_mod.is_repositioning(drone):
            return drone.staging
        if drone.current_task_id is None:
            return None
        task = self.state.tasks.get(drone.current_task_id)
        return task.cell if task else None

    def _abandon(self, drone: Drone, reason: str) -> None:
        task_id = drone.current_task_id
        if task_id is not None:
            task = self.state.tasks.get(task_id)
            if task is not None and task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                task.assigned_tick = None
        drone_mod.clear_task(drone)
        drone.state = DroneState.IDLE
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.TASK_ABANDONED,
                text=f"{drone.id} abandoned {task_id}: {reason}",
                severity="warning",
            )
        )

    def _step_idle(self) -> None:
        """Ask idle drones what to do while they wait (ADR 0009).

        Same ordering as the auction: the safety check first, then the policy.
        A drone too close to the return threshold, or out in severe weather,
        holds and is never asked, so no policy can learn to spend that reserve.
        """
        drones = self.state.drones.values()
        self._fleet_energy_history.append(sum(d.energy_used for d in drones))

        idle = [d for d in drones if d.state == DroneState.IDLE and d.current_task_id is None]
        idle_ids = {d.id for d in idle}
        newly_idle = idle_ids - self._idle_last_tick
        self._idle_last_tick = idle_ids

        allowed: list[Drone] = []
        for drone in idle:
            if self.safety.may_reposition(drone.battery, state_wind(self.state)).allowed:
                allowed.append(drone)
            else:
                drone_mod.stop_reposition(drone)

        every = self.config.idle.decision_every
        due = [d for d in allowed if self.state.tick % every == 0 or d.id in newly_idle]
        if not due:
            return

        fleet = self._fleet_energy()
        due_ids = {d.id for d in due}
        # Staging cells already claimed by drones not deciding this tick.
        taken = {d.staging for d in drones if d.staging is not None and d.id not in due_ids}
        for drone in due:
            ctx = IdleContext(
                observation=build_observation(self.state, drone, self.grid.revision),
                fleet=fleet,
                repositioning=drone.staging is not None,
            )
            action = self.idle_policy.decide(ctx)
            if action == IdleAction.ANTICIPATE:
                self._anticipate(drone, taken)
            else:
                drone_mod.stop_reposition(drone)

    def _anticipate(self, drone: Drone, taken: set[tuple[int, int, int]]) -> None:
        asset = staging_mod.anticipate_target(self.state, drone, self.config, taken)
        if asset is None:
            drone_mod.stop_reposition(drone)
            return
        taken.add(asset.cell)
        if staging_mod.already_there(drone, asset.cell):
            drone_mod.stop_reposition(drone)
            return
        if drone.staging == asset.cell and drone.path_index < len(drone.path):
            return  # already on its way; a replan would only churn path_rev
        path = self.planner.plan(drone.cell, asset.cell)
        if path is None:
            drone_mod.stop_reposition(drone)
            return
        drone.grid_rev_seen = self.grid.revision
        drone_mod.start_reposition(drone, asset.cell, path.cells)

    def _fleet_energy(self) -> FleetEnergy:
        drones = list(self.state.drones.values())
        live = [d for d in drones if d.state != DroneState.GROUNDED]
        history = self._fleet_energy_history
        span = len(history) - 1
        return FleetEnergy(
            mean_battery=float(np.mean([d.battery for d in live])) if live else 0.0,
            min_battery=min((d.battery for d in live), default=0.0),
            charging=sum(
                1 for d in drones if d.state in (DroneState.CHARGING, DroneState.RETURNING)
            ),
            ticks_since_recall=self.state.tick - self._last_recall_tick,
            drain_per_tick=(history[-1] - history[0]) / span if span > 0 else 0.0,
            recharges_recent=len(self._recharge_ticks),
        )

    def _step_movement(self, dt: float) -> None:
        for drone in self.state.drones.values():
            arrived = drone_mod.advance(drone, dt, self.config.drones)
            if arrived and drone_mod.is_repositioning(drone):
                drone_mod.stop_reposition(drone)  # there: hold until the next decision

    def _step_execution(self) -> None:
        for drone in self.state.drones.values():
            if drone.state == DroneState.MOVING:
                task = (
                    self.state.tasks.get(drone.current_task_id)
                    if drone.current_task_id
                    else None
                )
                if task is not None and drone_mod.is_at(drone, task.cell):
                    task.status = TaskStatus.IN_PROGRESS
                    drone_mod.begin_inspection(drone, task.inspection_duration)

            elif drone.state == DroneState.INSPECTING:
                drone.inspect_ticks_left -= 1
                if drone.inspect_ticks_left > 0:
                    continue
                self._complete_inspection(drone)

            elif drone.state == DroneState.RETURNING and drone_mod.is_at(
                drone, drone.home_base
            ):
                drone.state = DroneState.CHARGING

            elif drone.state == DroneState.CHARGING and drone.battery >= 99.5:
                drone.state = DroneState.IDLE

    def _complete_inspection(self, drone: Drone) -> None:
        task = self.state.tasks.get(drone.current_task_id) if drone.current_task_id else None
        if task is None:
            drone_mod.clear_task(drone)
            drone.state = DroneState.IDLE
            return

        asset = self.state.assets.get(task.asset_id)
        if asset is not None:
            self._report_inspection(drone, task)
        resolved = assets_mod.record_inspection(asset, self.state.tick) if asset else 0.0
        if asset is not None:
            anomalies_mod.resolve(self.state, asset.id, self.state.tick)

        task.status = TaskStatus.DONE
        task.completed_tick = self.state.tick
        drone.tasks_completed += 1
        drone_mod.clear_task(drone)
        drone.state = DroneState.IDLE

        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.TASK_COMPLETED,
                text=(
                    f"{drone.id} inspected {task.asset_id} "
                    f"(uncertainty resolved {resolved:.2f})"
                ),
            )
        )

    def _report_inspection(self, drone: Drone, task: Task) -> None:
        """Sense, then run the cross-check this inspection belongs to (ADR 0012)."""
        cfg = self.config.trust
        report: bool | float
        if cfg.sensing == "reading":
            report = trust_mod.read(
                self.state, drone, task.asset_id, self.sense_rng, cfg, self.config.seed
            )
        else:
            report = trust_mod.inspect(self.state, drone, task.asset_id, self.sense_rng, cfg)
        reports = self.state.crosschecks.get(task.asset_id)
        if reports is None:
            if not trust_mod.should_crosscheck(self.config.seed, task.id, cfg):
                self._repair_if_found(task.asset_id)
                return
            reports = self.state.crosschecks[task.asset_id] = []
        reports.append((drone.id, report))

        if cfg.sensing == "reading":
            verdict = trust_mod.settle_readings(reports, cfg)
        else:
            verdict = trust_mod.settle(reports)
        if verdict is None:
            self._request_verification(task.asset_id, [d for d, _ in reports])
            return
        del self.state.crosschecks[task.asset_id]
        self._repair_if_found(task.asset_id)
        if not cfg.update_trust:
            return
        for drone_id, agreed in verdict.items():
            peer = self.state.drones[drone_id]
            trust_mod.update_trust(peer, agreed, cfg)
            if peer.trust < cfg.alert_threshold and peer.in_service_until is None:
                trust_mod.raise_alert(self.state, peer)
                if cfg.maintenance_pull:
                    self._withdraw_for_service(peer)

    def _repair_if_found(self, asset_id: str) -> None:
        defect = trust_mod.open_defect(self.state, asset_id)
        if defect is not None and defect.found_tick is not None:
            defect.repaired = True

    def _request_verification(self, asset_id: str, inspected_by: list[str]) -> None:
        asset = self.state.assets[asset_id]
        task = tasks_mod.create_task(self.state, asset, self.config.tasks, origin="verify")
        task.exclude_drones = list(inspected_by)
        self.state.verification_tasks += 1

    def _withdraw_for_service(self, drone: Drone) -> None:
        drone.in_service_until = self.state.tick + self.config.trust.service_ticks
        if drone.state not in (DroneState.RETURNING, DroneState.CHARGING, DroneState.GROUNDED):
            self._force_return(drone, "maintenance")

    def _step_battery(self, dt: float) -> None:
        for drone in self.state.drones.values():
            was_flying = drone.state != DroneState.GROUNDED
            drone_mod.apply_battery(drone, dt, self.config.drones)

            if was_flying and drone.state == DroneState.GROUNDED:
                self._abandon_grounded(drone)
                continue

            if drone.state in (DroneState.CHARGING, DroneState.GROUNDED, DroneState.RETURNING):
                continue

            # In-flight safety: the same constraints as the bidding floor, applied
            # to a drone already committed.
            reason = self.safety.must_return_to_base(drone.battery, state_wind(self.state))
            if reason is not None:
                self._force_return(drone, reason)
                continue

            # The stranding fix. The sortie floor refuses any bid that would end
            # below the return threshold, so a drone a few points above it can win
            # nothing, yet is never low enough to be recalled: it sat idle in that
            # dead band for 36% of its idle time in `energy_scarce`, draining at
            # the idle rate. Docking it costs nothing it could have done
            # (docs/paper/notes.md, Finding 12).
            if (
                drone.state == DroneState.IDLE
                and drone.current_task_id is None
                and drone.battery < self.dock_battery
            ):
                self._force_return(drone, "recharge")

    def _abandon_grounded(self, drone: Drone) -> None:
        task_id = drone.current_task_id
        if task_id is not None:
            task = self.state.tasks.get(task_id)
            if task is not None and task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                task.assigned_tick = None
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.DRONE_GROUNDED,
                text=f"{drone.id} grounded: battery depleted",
                severity="critical",
            )
        )

    def _force_return(self, drone: Drone, reason: str) -> None:
        task_id = drone.current_task_id
        if task_id is not None:
            task = self.state.tasks.get(task_id)
            if task is not None and task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                task.assigned_tick = None

        if reason in ("low_battery", "recharge"):
            self._last_recall_tick = self.state.tick
            self._recharge_ticks.append(self.state.tick)
        drone_mod.clear_task(drone)
        drone.state = DroneState.RETURNING
        path = self.planner.plan(drone.cell, drone.home_base)
        drone_mod.assign_path(drone, path.cells if path else [])

        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.WEATHER_HOLD
                if reason == "severe_weather"
                else EventKind.DRONE_RETURNING,
                text=f"{drone.id} returning to base: {reason}",
                # Docking to recharge is routine; only an interrupted sortie or
                # weather is worth a manager's attention.
                severity="info" if reason == "recharge" else "warning",
            )
        )

    # -- driving ----------------------------------------------------------

    def run(self, ticks: int) -> None:
        for _ in range(ticks):
            self.tick()


def state_wind(state: SimState) -> float:
    return state.weather.wind_speed


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the CAUSE simulation headless.")
    parser.add_argument("--ticks", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--policy", choices=sorted(POLICIES), default="fixed")
    parser.add_argument("--idle", choices=sorted(IDLE_POLICIES), default="hold")
    parser.add_argument("--commitment", choices=sorted(COMMITMENT_POLICIES), default="none")
    parser.add_argument("--out", type=Path, default=None, help="write CSVs to this directory")
    args = parser.parse_args()

    config = SimConfig(seed=args.seed)
    policy = build_policy(args.policy, config)
    idle_policy = build_idle_policy(args.idle, config)
    commitment_policy = build_commitment_policy(args.commitment, config)

    sim = Simulation(
        config,
        policy=policy,
        metrics=MetricsLogger(run_dir=args.out),
        idle_policy=idle_policy,
        commitment_policy=commitment_policy,
    )
    sim.run(args.ticks)
    label = policy_label(policy, idle_policy, commitment_policy)
    summary = sim.metrics.finalise(sim.state, config, label)

    print(f"\n  CAUSE  |  policy={summary['policy']}  seed={summary['seed']}  "
          f"ticks={summary['ticks']}")
    print("  " + "-" * 56)
    for key in (
        "tasks_created",
        "tasks_completed",
        "completion_rate",
        "mean_latency_ticks",
        "p95_latency_ticks",
        "mean_wait_ticks",
        "total_energy",
        "load_gini",
        "drones_grounded",
        "final_mean_uncertainty",
    ):
        print(f"  {key:<26} {summary[key]}")
    if args.out:
        print(f"\n  wrote {args.out}")


if __name__ == "__main__":
    main()
