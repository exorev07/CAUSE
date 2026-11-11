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
import dataclasses
import math
from collections import deque
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import anomalies as anomalies_mod
from . import assets as assets_mod
from . import comms as comms_mod
from . import drone as drone_mod
from . import staging as staging_mod
from . import tasks as tasks_mod
from . import trust as trust_mod
from .bidding import auction
from .bidding.arbitrary import ArbitraryBidPolicy, _stable_unit_hash
from .bidding.commitment import (
    NO_COMMITMENT,
    Commitment,
    CommitmentContext,
    CommitmentPolicy,
    EnergySwitchPolicy,
    LearnedCommitmentPolicy,
    NoCommitmentPolicy,
    OpportunismPolicy,
    PreemptPolicy,
    PreemptReauctionCostPolicy,
    PreemptReauctionKeepPolicy,
    PreemptReauctionPolicy,
    PreemptReservePolicy,
    ReauctionPolicy,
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
from .config import AuctionConfig, SimConfig
from .grid import Grid, ReservationTable, Vertical
from .metrics import MetricsLogger
from .planner import Path as Route
from .planner import PathPlanner, octile_distance, route_slots
from .separation import SeparationTracker, is_airborne
from .types import (
    Asset,
    Award,
    BaseStation,
    Bid,
    Cell,
    Drone,
    DroneState,
    Event,
    EventKind,
    PendingReport,
    ShockRecord,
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
    # PPO, exported to numpy (ADR 0015). Needs a weights file to build.
    "learned": LearnedCommitmentPolicy,
    # Published strategies as baselines on the same spectrum (ADR 0019).
    "reauction": ReauctionPolicy,
    "opportunism": OpportunismPolicy,
    # Both ends of Finding 43 at once (exploratory).
    "preempt_reauction": PreemptReauctionPolicy,
    # The same, but re-auction keeps urgent claims (Finding 47 follow-up).
    "preempt_reauction_keep": PreemptReauctionKeepPolicy,
    # The same, with each decommit's hold priced where it is chosen (ADR 0023).
    "preempt_reauction_cost": PreemptReauctionCostPolicy,
}

# Commitment modes that refuse bundles (ADR 0019 §A): their release and switch
# steps assume one view of every assignment, and a bundle tail is a second one.
_NO_BUNDLE_COMMITMENT = (
    ReauctionPolicy, OpportunismPolicy, PreemptReauctionPolicy, PreemptReauctionKeepPolicy,
    PreemptReauctionCostPolicy,
)
# Re-auction runs per comms component (ADR 0020); opportunism's announcements
# still come from ground's ledger, so it alone refuses comms.
_NO_COMMS_COMMITMENT = (OpportunismPolicy,)


def load_neutral_centre(threshold: float, spread: float) -> float:
    """Centre c of U[c - w, c + w] with E[1/x] = 1/threshold (ADR 0019 §B).

    For U[c - w, c + w], E[1/x] = ln((c + w) / (c - w)) / 2w, which falls as c
    rises, so bisection on c in (w, w + 10) finds it. Above `threshold`, since
    1/x is convex.
    """
    target = 1.0 / threshold
    lo, hi = spread + 1e-9, spread + 10.0
    for _ in range(100):
        mid = (lo + hi) / 2.0
        if math.log((mid + spread) / (mid - spread)) / (2.0 * spread) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


@dataclass
class _Held:
    """An assignment a re-auction released, kept to tell churn from a no-op."""

    task_id: str
    assigned_tick: int | None
    claim_tick: int | None
    claim_distance: float
    flown: float  # cells flown towards the task since the claim

# Window over which the fleet's drain rate is measured for idle decisions.
DRAIN_WINDOW_TICKS = 100


@dataclass
class _BundleEnd:
    """Where one drone's bundle ends, for pricing the next append (ADR 0017 §1).

    `floor_obs` is the drone now (what the floor judges); `obs` is the drone
    projected to `cell` (what the policy sees). Equal for a free drone.
    """

    cell: Cell
    lead_ticks: float
    energy: float
    size: int
    floor_obs: Observation
    obs: Observation
    topping_up: bool


# "greedy" is the default and never written in a spec, so a bare name keeps
# meaning exactly what it meant in every earlier campaign.
NON_DEFAULT_RESOLVERS = (
    frozenset(auction.RESOLVERS) | auction.BUNDLE_RESOLVERS
) - {"greedy"}


def split_policy_spec(spec: str) -> tuple[str, str, str]:
    """"urgency+anticipate+preempt" -> ("urgency", "anticipate", "preempt").

    The first part is the bid policy; any further part names an idle or a
    commitment policy (the registries share no names). Omitted parts take their
    defaults, so a bare name is reported exactly as every earlier run was.
    A non-default resolver ("+optimal") is accepted and read by `auction_of`:
    it is config, not a policy, but naming it in the spec is what puts greedy
    and optimal side by side in one scenario for `analyze.py` to pair.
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
        elif part in NON_DEFAULT_RESOLVERS:
            continue
        else:
            known = (sorted(IDLE_POLICIES) + sorted(COMMITMENT_POLICIES)
                     + sorted(NON_DEFAULT_RESOLVERS))
            raise KeyError(f"unknown idle or commitment policy {part!r}; known: {known}")
    return bid, idle, commitment


def auction_of(spec: str) -> str:
    """The resolver a policy spec names: "urgency+optimal" -> "optimal"."""
    named = [p for p in spec.split("+")[1:] if p in NON_DEFAULT_RESOLVERS]
    return named[-1] if named else "greedy"


def policy_label(
    bid: BidPolicy,
    idle: IdlePolicy,
    commitment: CommitmentPolicy | None = None,
    resolver: str = "greedy",
) -> str:
    """Inverse of `split_policy_spec` and `auction_of`: the name a run is reported under."""
    parts = [bid.name]
    if idle.name != "hold":
        parts.append(idle.name)
    if commitment is not None and commitment.name != "none":
        parts.append(commitment.name)
    if resolver != "greedy":
        parts.append(resolver)
    return "+".join(parts)


def build_idle_policy(name: str, config: SimConfig) -> IdlePolicy:
    return IDLE_POLICIES[name]()


def build_commitment_policy(name: str, config: SimConfig) -> CommitmentPolicy:
    policy_cls = COMMITMENT_POLICIES[name]
    if policy_cls is LearnedCommitmentPolicy:
        return LearnedCommitmentPolicy.load(config.drones.count)
    if policy_cls is OpportunismPolicy:
        return OpportunismPolicy(config.commitment.switch_margin)
    return policy_cls()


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


def build_observation(
    state: SimState,
    drone: Drone,
    grid_revision: int,
    heard: frozenset[str] | None = None,
    open_count: int | None = None,
) -> Observation:
    """What this drone is allowed to know right now.

    `heard` is the drone's comms component (ADR 0013): peers and fleet
    aggregates come from it alone. None means comms are off and everything is
    visible. `open_count` overrides the open-task count for a component out of
    ground contact, which knows only its own view. No shipping policy reads
    these fields; what comms change for them is which tasks they may bid on.
    """
    peers: list[PeerSnapshot] = []
    for other in state.drones.values():
        if other.id == drone.id or other.state == DroneState.GROUNDED:
            continue
        if heard is not None and other.id not in heard:
            continue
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

    live = [
        d
        for d in state.drones.values()
        if d.state != DroneState.GROUNDED and (heard is None or d.id in heard)
    ]
    fleet_mean_battery = float(np.mean([d.battery for d in live])) if live else 0.0
    if open_count is None:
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

        self.grid = Grid(
            self.config.grid, Vertical.from_config(self.config.altitude, self.config.drones)
        )
        # Zero when flat, so no route ever has a layer change to time.
        self.ticks_per_layer = self.grid.vertical.ticks_per_layer if self.grid.layers > 1 else 0.0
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
        resolver = self.config.auction.resolver
        # Bundles (ADR 0017). Per-round resolution stays greedy's; the bundle
        # rounds go through _bundle_round instead of self.resolve.
        self.bundling = resolver in auction.BUNDLE_RESOLVERS
        self.firm_tails = resolver == "cbba_firm"
        if resolver not in auction.RESOLVERS and not self.bundling:
            # Same reasoning as trust.sensing below: a typo must not run greedy.
            raise ValueError(f"unknown auction.resolver {resolver!r}")
        if self.bundling and self.config.comms.enabled:
            # A tail held out of ground contact needs the ledger of ADR 0013 4-5
            # extended to whole bundles. Not built: ADR 0017 is evaluated with
            # comms off, so refuse rather than run something half-defined.
            raise ValueError("bundle resolvers do not support comms (ADR 0017)")
        if self.config.auction.bundle_max < 1:
            raise ValueError("auction.bundle_max must be at least 1")
        self.resolve = auction.RESOLVERS.get(resolver, auction.resolve)
        # Same reasoning as bundles under comms: refuse, never half-run.
        if isinstance(self.commitment_policy, _NO_BUNDLE_COMMITMENT) and self.bundling:
            raise ValueError(f"{self.commitment_policy.name} does not support bundles (ADR 0019)")
        if isinstance(self.commitment_policy, _NO_COMMS_COMMITMENT) and self.config.comms.enabled:
            raise ValueError(f"{self.commitment_policy.name} does not support comms (ADR 0020)")
        self.decommit_cost = self.config.commitment.decommit_cost_ticks
        if self.decommit_cost < 0:
            raise ValueError("commitment.decommit_cost_ticks must be >= 0")
        if self.decommit_cost and self.config.reservations.enabled:
            # A held drone would miss every slot its reserved route was timed for.
            raise ValueError("commitment.decommit_cost_ticks does not support reservations")
        # This tick's re-auction releases, while its auction runs (ADR 0023).
        self._released_now: dict[str, _Held] = {}
        # A task completed since the last auction: what a re-auction waits for.
        self._completed_since_auction = False
        # Under comms the trigger is per component instead (ADR 0020 §1): the
        # drones freed since the last re-auction step, wherever they now are.
        self._freed_since_auction: set[str] = set()
        # drone -> (task, drones it took that task over from out of contact),
        # so ground reads the handover as one, not a conflict (ADR 0020 §3).
        self._supersedes: dict[str, tuple[str, frozenset[str]]] = {}
        # Tasks open at the last switch step, so opportunism sees only new ones.
        self._open_seen: set[str] = set()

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
        self._spread_thresholds()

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
        # Shocks fired from the dashboard, newest last; read only to build frames.
        self.shocks: list[ShockRecord] = []

        # Comms (ADR 0013). None while comms are off, which every code path
        # reads as "one component holding everyone, ground included".
        self.topology: comms_mod.Topology | None = None
        # drone -> (tick of the freshest ground knowledge behind it, task ids it
        # believes open). Only read for drones out of ground contact.
        self._views: dict[str, tuple[int, set[str]]] = {}
        # component index -> task ids it believes open, for this tick.
        self._comp_open: dict[int, set[str]] = {}
        self._tasks_announced: int = 0  # next_task_seq at the last comms step
        # Drones flying the lost-link procedure (ADR 0013, Finding 29).
        self._lost_link: set[str] = set()

        # Reservations and separation (ADR 0014). Pads are never reserved or
        # checked: a base has several, and landing slots are out of scope.
        self._pads: frozenset[Cell] = frozenset(b.cell for b in base_stations)
        self.separation = SeparationTracker(
            self.config.reservations.separation_cells,
            [b.cell for b in base_stations],
            [a.cell for a in self.state.assets.values()],
            spacing=self.config.altitude.layer_spacing_cells if self.grid.layers > 1 else 0.0,
        )
        # (x, y, height in cells) before this tick's movement.
        self._pos_before: dict[str, tuple[float, float, float]] = {}

        # 2.5D (ADR 0016 §5): close-inspection assets are approached level.
        if self.grid.layers > 1:
            self.planner.level_goals = frozenset(
                a.cell for a in self.state.assets.values() if a.requires_close_inspection
            )
            self.planner.approach_cells = self.config.altitude.approach_cells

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

    def _spread_thresholds(self) -> None:
        """Give each asset its own generation threshold (ADR 0019 §B).

        From a stream of its own, like faults: drawing from the main stream
        would also move weather and anomalies, so a spread world would differ
        from the uniform one in more than task value.

        The range is centred so the mean of 1/threshold is unchanged. An asset
        generates tasks at a rate of roughly 1/threshold, so a range centred on
        the threshold itself raised load (+14% tasks at w = 0.2, +33% at 0.3 on
        the gate), and spread would have been confounded with load.
        """
        spread = self.config.tasks.threshold_spread
        if spread <= 0.0:
            return
        base = self.config.tasks.generation_threshold
        if spread >= base:
            raise ValueError("tasks.threshold_spread must stay below generation_threshold")
        centre = load_neutral_centre(base, spread)
        rng = np.random.default_rng([self.config.seed, 19])  # 17 is ADR 0018's zone stream
        for asset_id in sorted(self.state.assets):
            self.state.assets[asset_id].generation_threshold = float(
                rng.uniform(centre - spread, centre + spread)
            )

    def _scatter_obstacles(self) -> None:
        """Place building blocks so A* has something to route around."""
        g = self.config.grid
        count = max(4, (g.width * g.height) // 2500)
        for _ in range(count):
            w = int(self.rng.integers(4, 14))
            h = int(self.rng.integers(4, 14))
            x = int(self.rng.integers(1, max(2, g.width - w - 1)))
            y = int(self.rng.integers(1, max(2, g.height - h - 1)))
            # Draw only when the share is set, or every later draw would shift
            # and the default world would stop reproducing.
            low = self.config.altitude.low_obstacle_fraction
            on_l0_only = low > 0.0 and g.layers > 1 and bool(self.rng.random() < low)
            self.grid.add_obstacle_rect(x, y, x + w, y + h, 0 if on_l0_only else None)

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
            )
        return drones

    # -- commands ---------------------------------------------------------

    def queue_command(self, command) -> None:
        """Accept a manager command for application at the next tick boundary."""
        self._pending.append(command)

    # -- the tick loop ----------------------------------------------------

    def tick(self) -> None:
        """Advance the world one step. The order here is the architecture."""
        if not self.begin_tick():
            return
        self._step_commitment()             # 2b
        self.finish_tick()

    # The tick is split around step 2b so the RL environment can stop exactly
    # where the simulation consults the commitment policy, hand the context to
    # the learner, and resume with its answer (experiments/rl). tick() is the
    # only other caller, so the order cannot diverge between the two.

    def begin_tick(self) -> bool:
        """Steps 1-2a. False, and nothing advanced, while paused."""
        if self.state.paused:
            return False
        self.state.tick += 1
        self._step_environment(self.config.dt)  # 1
        self._step_task_generation()        # 2
        self._step_comms()                  # 2a
        return True

    def finish_tick(self) -> None:
        """Steps 2c-8, under whatever `self.commitment` now holds."""
        dt = self.config.dt
        released = self._step_reauction()   # 2b2
        self._released_now = released       # read by _hold_lead during step 3
        self._step_reservations()           # 2c
        awards = self._step_auction()       # 3
        self._released_now = {}
        self._settle_reauction(released)    # 3a
        self._step_preempt()                # 3b
        self._step_switch()                 # 3b2
        self._refresh_ground_views()        # 3c
        self._step_replan()                 # 4
        self._step_idle()                   # 4b
        self._step_movement(dt)             # 5
        self._step_execution()              # 6
        self._step_separation()             # 6b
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
                drone.alert_open = False

    def _apply_pending_commands(self) -> None:
        pending, self._pending = self._pending, []
        for command in pending:
            command(self)  # commands are callables; see commands.py (Step 3)

    def _step_task_generation(self) -> None:
        tasks_mod.generate_tasks(self.state, self.config.tasks)
        tasks_mod.expire_stale_tasks(self.state, self.config.tasks)

    # -- comms (ADR 0013) -------------------------------------------------

    def _step_comms(self) -> None:
        """Who hears whom this tick, and what that lets each side learn.

        Ground syncs with every drone it can reach (reports in, claims
        reconciled), then each component pools what its members know. Off, this
        does nothing at all, so every earlier result reproduces.
        """
        cfg = self.config.comms
        if not cfg.enabled:
            return
        tasks_before = self._tasks_announced
        self._tasks_announced = self.state.next_task_seq
        topo = comms_mod.connect(self.state, cfg, self.config.seed)
        self.topology = topo

        live = [d for d in self.state.drones.values() if d.state != DroneState.GROUNDED]
        self.state.drone_ticks += len(live)
        self.state.out_of_contact_ticks += sum(1 for d in live if not topo.ground_knows(d.id))

        self._sync_ground()
        self._merge_views()

        tx = self.state.comms_tx
        tx["heartbeat"] += sum(topo.broadcast_cost(d.id) for d in live)
        tx["event"] += (self.state.next_task_seq - tasks_before) * topo.broadcast_cost(
            comms_mod.GROUND
        )

    def _sync_ground(self) -> None:
        """Reconcile ground's ledger with every drone it hears (ADR 0013 4-5)."""
        topo = self.topology
        assert topo is not None
        connected = [
            d for d in sorted(self.state.drones.values(), key=lambda d: d.id)
            if topo.ground_knows(d.id)
        ]

        # 1. Reports, oldest first, so the belief replays in the order it happened.
        due = sorted(
            ((r, d) for d in connected for r in d.pending_reports),
            key=lambda pair: (pair[0].tick, pair[1].id),
        )
        for d in connected:
            d.pending_reports = []
        for report, d in due:
            self._deliver_late(d, report)

        # 2. Claims ground holds for drones that have since dropped them.
        holding = {d.id: d.current_task_id for d in connected}
        for task in self.state.tasks.values():
            if task.status not in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                continue
            holder = task.assigned_drone_id
            if holder in holding and holding[holder] != task.id:
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                task.assigned_tick = None

        # 3. Claims ground has not heard of. Higher bid keeps the task, ties to
        # the lower drone id: the same rule as auction.resolve().
        for d in connected:
            task = self.state.tasks.get(d.current_task_id) if d.current_task_id else None
            if task is None:
                continue
            holder = task.assigned_drone_id
            if holder == d.id and task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
                continue
            if task.status in (TaskStatus.OPEN, TaskStatus.FAILED):
                # FAILED: it expired while nobody ground could hear was on it.
                self._ground_accepts(d, task)
            elif task.status == TaskStatus.DONE:
                self._lose_claim(d, f"{task.id} already done")
            elif (
                holder is None
                or self._took_over(d, task, holder)
                or (d.claim_value, holder) > (task.claim_value, d.id)
            ):
                # (value, other id) > (their value, my id): higher value, or a
                # tie broken towards the lower id. A handover is no conflict.
                rival = self.state.drones.get(holder) if holder else None
                self._ground_accepts(d, task)
                if (
                    rival is not None
                    and topo.ground_knows(rival.id)
                    and rival.current_task_id == task.id
                ):
                    self._lose_claim(rival, f"{task.id} lost to {d.id}")
                # Out of contact, the rival finds out at its own sync.
            else:
                self._lose_claim(d, f"{task.id} lost to {holder}")
        # Ground now knows every claim these drones hold, so their handover
        # notes are spent.
        for d in connected:
            self._supersedes.pop(d.id, None)

    def _took_over(self, drone: Drone, task: Task, holder: str) -> bool:
        """Whether `holder` gave this task up in a re-auction `drone` took part in."""
        entry = self._supersedes.get(drone.id)
        return entry is not None and entry[0] == task.id and holder in entry[1]

    def _ground_accepts(self, drone: Drone, task: Task) -> None:
        inspecting = drone.state == DroneState.INSPECTING
        task.status = TaskStatus.IN_PROGRESS if inspecting else TaskStatus.ASSIGNED
        task.assigned_drone_id = drone.id
        task.assigned_tick = drone.claim_tick
        task.claim_value = drone.claim_value

    def _lose_claim(self, drone: Drone, reason: str) -> None:
        """Drop a claim that lost a conflict. The flight towards it was wasted."""
        topo = self.topology
        assert topo is not None
        self.state.conflicting_awards += 1
        self.state.wasted_flight_distance += drone.distance_travelled - drone.claim_distance
        self.state.comms_tx["event"] += topo.hops.get(drone.id, 1)
        task_id = drone.current_task_id
        drone_mod.clear_task(drone)
        if drone.state in (DroneState.MOVING, DroneState.INSPECTING):
            drone.state = DroneState.IDLE
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.TASK_ABANDONED,
                text=f"{drone.id} dropped {task_id}: {reason}",
            )
        )

    def _deliver_late(self, drone: Drone, report: PendingReport) -> None:
        """An inspection done out of contact finally reaches ground."""
        topo = self.topology
        assert topo is not None
        task = self.state.tasks.get(report.task_id)
        if task is None:
            return
        self.state.report_delays.append(self.state.tick - report.tick)
        self.state.comms_tx["event"] += topo.hops.get(drone.id, 1)
        resolved = self._apply_report(
            drone.id, task, report.report, report.tick, report.claim_tick, late=True
        )
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.TASK_COMPLETED,
                text=(
                    f"{drone.id} reported {task.asset_id}, "
                    f"{self.state.tick - report.tick} ticks late "
                    f"(uncertainty resolved {resolved:.2f})"
                ),
            )
        )

    def _merge_views(self) -> None:
        """Each component pools what its members believe is open (ADR 0013 2).

        The freshest ground knowledge in the component wins: whoever synced last
        knows of every task the others do, and which of them have been taken.
        A member's own claim or unreported inspection is removed, so the
        component never auctions work one of its own already has.
        """
        topo = self.topology
        assert topo is not None
        self._comp_open = {}
        for idx, members in enumerate(topo.components):
            drones = [self.state.drones[n] for n in sorted(members) if n != comms_mod.GROUND]
            if idx == 0:
                continue  # ground's members read the ledger; see _refresh_ground_views
            views = [self._views.get(d.id, (-1, set())) for d in drones]
            stamp = max(v[0] for v in views)
            fresh = [v[1] for v in views if v[0] == stamp]
            known = set(fresh[0]).intersection(*fresh[1:])
            for d in drones:
                if d.current_task_id is not None:
                    known.discard(d.current_task_id)
                for report in d.pending_reports:
                    known.discard(report.task_id)
            self._comp_open[idx] = known
            for d in drones:
                self._views[d.id] = (stamp, known)
        self._refresh_ground_views()

    def _refresh_ground_views(self) -> None:
        """Drones ground hears leave this tick knowing its ledger, awards included."""
        topo = self.topology
        if topo is None:
            return
        ledger = {t.id for t in self.state.tasks.values() if t.status == TaskStatus.OPEN}
        for node in topo.components[0]:
            if node != comms_mod.GROUND:
                self._views[node] = (self.state.tick, ledger)

    def _step_auction(self) -> list[Award]:
        """Collect bids and award tasks.

        The ordering inside `_price` is the architectural claim:
        floor -> planner -> policy. A* is skipped for floor-rejected candidates,
        which is both correct and the fast path.
        """
        leave_charger = self.config.drones.min_battery_to_leave_charger
        if self.bundling and not self.firm_tails:
            # A replanned tail is a plan, not a promise (ADR 0017 §5): every
            # unstarted tail goes back in the pool and the bundles are rebuilt.
            for drone in self.state.drones.values():
                self._release_tail(drone)
        all_awards: list[Award] = []
        # One auction per comms component (ADR 0013); exactly one with comms off.
        for candidates, open_tasks in self._auction_groups():
            if self.bundling:
                awards = self._bundle_round(candidates, open_tasks, leave_charger)
            else:
                awards = self._auction_round(candidates, open_tasks, leave_charger)
            all_awards.extend(awards)

        self._awards_last_tick = all_awards
        self.state.last_awards = all_awards
        return all_awards

    def _auction_groups(self) -> list[tuple[list[Drone], list[Task]]]:
        """(bidders, tasks they believe open) for each group that auctions together."""
        free = [
            d
            for d in self.state.drones.values()
            if d.is_available_to_bid() and d.current_task_id is None
        ]
        topo = self.topology
        if topo is None:
            open_tasks = [t for t in self.state.tasks.values() if t.status == TaskStatus.OPEN]
            return [(free, open_tasks)]
        groups: list[tuple[list[Drone], list[Task]]] = []
        for idx, members in enumerate(topo.components):
            bidders = [d for d in free if d.id in members]
            if not bidders:
                continue
            if idx == 0:
                open_tasks = [
                    t for t in self.state.tasks.values() if t.status == TaskStatus.OPEN
                ]
            else:
                known = self._comp_open.get(idx, set())
                # A manager cancel is treated as heard fleet-wide at once: it is
                # a dashboard command, never part of an experiment (cancel_task).
                open_tasks = [
                    t for t in self.state.tasks.values()
                    if t.id in known and t.status != TaskStatus.CANCELLED
                ]
            groups.append((bidders, open_tasks))
        return groups

    def _comms_view(self, drone: Drone) -> tuple[frozenset[str] | None, int | None]:
        """(component, open-task count it knows) for build_observation."""
        topo = self.topology
        if topo is None:
            return None, None
        idx = topo.index.get(drone.id)
        if idx is None or idx == 0:
            return topo.members(drone.id), None
        return topo.components[idx], len(self._comp_open.get(idx, ()))

    def _price(
        self,
        drone: Drone,
        task: Task,
        floor_obs: Observation,
        obs: Observation,
        start: Cell,
        topping_up: bool,
        lead_ticks: float = 0.0,
        committed: float = 0.0,
    ) -> Bid | None:
        """One candidate bid, or None: floor -> planner -> policy, in that order.

        `floor_obs` is the drone as it is now, which the floor judges; `obs` is
        what the policy sees, which for a bundle bid is the drone projected to
        the end of its bundle (ADR 0017 §2). `start`, `lead_ticks` and
        `committed` (battery) describe that end. For a free drone they are its
        cell and zero, `obs is floor_obs`, and this is the greedy bid exactly.
        """
        view = self._admit(drone, task, floor_obs, topping_up)
        if view is None:
            return None
        return self._route_bid(drone, task, view, obs, start, lead_ticks, committed)

    def _admit(
        self, drone: Drone, task: Task, floor_obs: Observation, topping_up: bool
    ) -> TaskView | None:
        """The checks before any route is planned; the task's view if all pass."""
        if drone.id in task.exclude_drones:
            return None  # a cross-check needs an independent inspector
        # Charging discipline: a drone still topping up bids on urgent work
        # only. Operational, not a policy choice, so it sits here with the
        # floor rather than behind any seam (Finding 19).
        if topping_up and not self._is_urgent(task):
            return None
        view = task_view(task)

        # THE FLOOR, FIRST. The policy is never asked about a bid this rejects,
        # so it cannot learn to override it.
        if not self.safety.check(floor_obs, view).allowed:
            return None
        return view

    def _bound(self, drone: Drone, task: Task, view: TaskView, obs: Observation) -> float | None:
        """An upper bound on a free drone's bid, without A* (`resolve_lazy`).

        No route is shorter than the octile distance, so a `route_monotone`
        policy scored on it can only bid lower once the real route is known.
        The slack covers summation order: a route's cost is summed step by
        step, the distance in one expression, and the two can differ in the
        last bits. None when even that route fails the sortie floor, so the
        real one would too. Bid noise scales both the same way (`_noise` is
        positive and known before A*), so the bound survives it.
        """
        start, goal = drone.cell, task.cell
        cost = max(0.0, octile_distance(start, goal) - 1e-6)
        energy = self.safety.sortie_energy(cost, task.inspection_duration)
        if not self.safety.check_sortie(drone.battery, energy).allowed:
            return None
        ctx = BidContext(
            observation=obs,
            task=view,
            path_cost=cost * self._noise(drone.id, task.id),
            path_length=max(abs(start[0] - goal[0]), abs(start[1] - goal[1])),
            reachable=True,
            sortie_energy=energy,
        )
        return self.policy.score(ctx)[0]

    def _noise(self, drone_id: str, task_id: str) -> float:
        """How wrong this drone's route estimate is for this task, this tick (item 16).

        Log-normal, so it is positive (a lower bound times it stays a lower
        bound, `_bound`) and median-unbiased. Drawn from a hash, never from
        `state.rng`, so every policy still runs in the same world (ADR 0007).
        """
        sigma = self.config.auction.bid_noise
        if sigma == 0.0:
            return 1.0
        key = (str(self.config.seed), drone_id, task_id, str(self.state.tick), "bid_noise")
        u1 = _stable_unit_hash(*key, "a")
        u2 = _stable_unit_hash(*key, "b")
        z = math.sqrt(-2.0 * math.log(1.0 - u1)) * math.cos(2.0 * math.pi * u2)  # Box-Muller
        return math.exp(sigma * z)

    def _route_bid(
        self,
        drone: Drone,
        task: Task,
        view: TaskView,
        obs: Observation,
        start: Cell,
        lead_ticks: float = 0.0,
        committed: float = 0.0,
    ) -> Bid | None:
        """The rest of `_price`, for a candidate `_admit` passed: planner, then policy."""
        path = self.planner.plan(start, task.cell)
        if path is None:
            return None

        # Second half of the floor, once the route is priced. Still before the
        # policy, so the ordering guarantee is unchanged. Bids and the floor read
        # the physical cost: layer preferences shape the route, never what it is
        # judged to cost (ADR 0016 §3). A bundle must be affordable whole: the
        # work already committed plus this leg (ADR 0017 §3).
        energy = self.safety.sortie_energy(path.flight_cost, task.inspection_duration)
        if not self.safety.check_sortie(drone.battery, committed + energy).allowed:
            return None

        ctx = BidContext(
            observation=obs,
            task=view,
            path_cost=path.flight_cost * self._noise(drone.id, task.id),
            path_length=len(path.cells),
            reachable=True,
            sortie_energy=energy,
            lead_cells=lead_ticks * self.config.drones.speed,
        )
        value, components = self.policy.score(ctx)
        if not np.isfinite(value):
            return None
        return Bid(
            drone_id=drone.id,
            task_id=task.id,
            value=value,
            components=components,
            path_cost=path.flight_cost,
        )

    def _auction_round(
        self, candidates: list[Drone], open_tasks: list[Task], leave_charger: float
    ) -> list[Award]:
        if not open_tasks or not candidates:
            return []
        # Greedy with a route-monotone policy prices lazily: same awards, a
        # fraction of the A* searches (`resolve_lazy`, roadmap item 15).
        lazy = self.resolve is auction.resolve and getattr(self.policy, "route_monotone", False)
        bids: list[Bid] = []
        pairs: list[auction.Candidate] = []
        for drone in candidates:
            heard, open_count = self._comms_view(drone)
            obs = build_observation(self.state, drone, self.grid.revision, heard, open_count)
            topping_up = drone.state == DroneState.CHARGING and drone.battery < leave_charger
            if drone.in_service_until is not None:
                continue  # withdrawn for servicing (ADR 0012)
            for task in open_tasks:
                if not lazy:
                    bid = self._price(
                        drone, task, obs, obs, drone.cell, topping_up,
                        lead_ticks=self._hold_lead(drone, task),
                    )
                    if bid is not None:
                        bids.append(bid)
                    continue
                view = self._admit(drone, task, obs, topping_up)
                if view is None:
                    continue
                # Bounded with no lead: a lead only lowers a route-monotone
                # bid, so the bound stays an upper bound.
                bound = self._bound(drone, task, view, obs)
                if bound is not None:
                    handle = (drone, task, view, obs)
                    pairs.append(auction.Candidate(bound, task.id, drone.id, handle))

        def evaluate(c: auction.Candidate) -> Bid | None:
            drone, task, view, obs = c.handle
            return self._route_bid(
                drone, task, view, obs, drone.cell, lead_ticks=self._hold_lead(drone, task)
            )

        if lazy:
            awards, bids = auction.resolve_lazy(pairs, evaluate)
        else:
            awards = self.resolve(bids)

        if self.topology is not None:
            # Request-response traffic: each bidder floods its bid vector, each
            # award is flooded back (ADR 0013 §8).
            cost = self.topology.broadcast_cost(candidates[0].id)
            bidders = {b.drone_id for b in bids}
            # Lazy pricing skips bids; a drone still bids if any of its would stand.
            for c in pairs:
                if c.drone_id not in bidders and evaluate(c) is not None:
                    bidders.add(c.drone_id)
            self.state.comms_tx["request"] += cost * (len(bidders) + len(awards))

        for award in awards:
            self._assign(award)
        return awards

    def _hold_lead(self, drone: Drone, task: Task) -> float:
        """Ticks of decommit hold this award would cost, priced as delay (ADR 0023).

        0.0 unless the commitment prices holds, and always 0.0 at k = 0, so the
        auction is then exactly the cost-blind one. Three parts: a held drone
        cannot move until its hold ends; a drone this tick's re-auction released
        is held k ticks if it takes anything but its own task back; and taking a
        released task from its holder holds that holder k ticks, which the
        taker pays for, so a switch has to beat the hold it causes.
        """
        if not self.commitment.price_holds or not self.decommit_cost:
            return 0.0
        k = float(self.decommit_cost)
        own = self._released_now.get(drone.id)
        if own is not None and own.task_id != task.id:
            lead = k
        else:
            lead = float(max(0, drone.held_until - self.state.tick))
        if any(h.task_id == task.id for d, h in self._released_now.items() if d != drone.id):
            lead += k
        return lead

    def _soonest_free(self, task: Task, exclude: str) -> float:
        """Ticks until a busy drone other than `exclude` could reach `task` (ADR 0023).

        Finish its current job (remaining hold, flight, inspection), then fly
        over. Octile distances, so the estimate is optimistic and the gate it
        feeds errs towards not preempting. inf when no drone is busy.
        """
        speed = self.config.drones.speed
        tick = self.state.tick
        best = math.inf
        for d in self.state.drones.values():
            if d.id == exclude or d.current_task_id is None:
                continue
            current = self.state.tasks.get(d.current_task_id)
            if current is None:
                continue
            if d.state == DroneState.MOVING:
                busy = (
                    max(0, d.held_until - tick)
                    + octile_distance(d.cell, current.cell) / speed
                    + current.inspection_duration
                )
            elif d.state == DroneState.INSPECTING:
                busy = float(d.inspect_ticks_left)
            else:
                continue
            best = min(best, busy + octile_distance(current.cell, task.cell) / speed)
        return best

    def _bundle_round(
        self, free: list[Drone], open_tasks: list[Task], leave_charger: float
    ) -> list[Award]:
        """CBBA's converged allocation over free and busy drones (ADR 0017 §1, §4).

        Free drones start where they are; busy ones start where their committed
        work ends. Awards to a free drone's first task go through `_assign`
        (reserve, route, claim), exactly as greedy's do; every later award is an
        append behind work the drone already holds.
        """
        if not open_tasks:
            return []
        bundle_max = self.config.auction.bundle_max
        ends: dict[str, _BundleEnd] = {}
        for drone in free:
            if drone.in_service_until is not None:
                continue  # withdrawn for servicing (ADR 0012)
            obs = build_observation(self.state, drone, self.grid.revision)
            topping_up = drone.state == DroneState.CHARGING and drone.battery < leave_charger
            ends[drone.id] = _BundleEnd(drone.cell, 0.0, 0.0, 0, obs, obs, topping_up)
        for drone in self.state.drones.values():
            if drone.id in ends or not self._may_extend(drone, bundle_max):
                continue
            end = self._bundle_end(drone)
            if end is not None:
                ends[drone.id] = end
        if not ends:
            return []

        tasks = {t.id: t for t in open_tasks}
        drones = self.state.drones

        def price(drone_id: str, task_id: str) -> Bid | None:
            e = ends[drone_id]
            return self._price(
                drones[drone_id], tasks[task_id], e.floor_obs, e.obs, e.cell,
                e.topping_up, e.lead_ticks, e.energy,
            )

        def extend(bid: Bid) -> None:
            task = tasks[bid.task_id]
            self._extend_end(ends[bid.drone_id], drones[bid.drone_id], task, bid.path_cost)

        awards = auction.resolve_bundles(
            list(ends), {d: e.size for d, e in ends.items()}, list(tasks),
            price, extend, bundle_max,
        )
        refused: set[str] = set()
        for award in awards:
            drone = drones[award.drone_id]
            if drone.id in refused:
                continue  # its first task did not take; later ones were priced from it
            if drone.current_task_id is None:
                self._assign(award)
                if drone.current_task_id != award.task_id:
                    refused.add(drone.id)
                continue
            self._append(drone, tasks[award.task_id], award)
        return awards

    def _may_extend(self, drone: Drone, bundle_max: int) -> bool:
        """Whether a busy drone can take more work behind what it holds (ADR 0017 §4)."""
        return (
            drone.state in (DroneState.MOVING, DroneState.INSPECTING)
            and drone.current_task_id is not None
            and drone.in_service_until is None
            and len(drone.bundle) < bundle_max
        )

    def _bundle_end(self, drone: Drone) -> _BundleEnd | None:
        """Where, when and on how much battery a busy drone's committed work ends."""
        head = self.state.tasks.get(drone.current_task_id or "")
        if head is None:
            return None
        if drone.state == DroneState.MOVING:
            fly, inspect = drone_mod.remaining_flight(drone), head.inspection_duration
        else:
            fly, inspect = 0.0, drone.inspect_ticks_left
        obs = build_observation(self.state, drone, self.grid.revision)
        end = _BundleEnd(
            head.cell,
            fly / self.config.drones.speed + inspect,
            self.safety.sortie_energy(fly, inspect),
            0,
            obs,
            obs,
            False,
        )
        for task_id in drone.bundle:
            if task_id == head.id:
                end.size += 1
                continue
            task = self.state.tasks.get(task_id)  # a firm tail, already held
            path = self.planner.plan(end.cell, task.cell) if task is not None else None
            if task is None or path is None:
                return None  # cannot say where it ends, so it does not bid
            self._extend_end(end, drone, task, path.flight_cost)
        self._project(end, drone)
        return end

    def _extend_end(self, end: _BundleEnd, drone: Drone, task: Task, leg: float) -> None:
        """Move a bundle's end past one more task: fly the leg, then inspect."""
        end.cell = task.cell
        end.lead_ticks += leg / self.config.drones.speed + task.inspection_duration
        end.energy += self.safety.sortie_energy(leg, task.inspection_duration)
        end.size += 1
        self._project(end, drone)

    def _project(self, end: _BundleEnd, drone: Drone) -> None:
        """What the policy sees for a bid from this end: the drone as it will be there."""
        end.obs = dataclasses.replace(
            end.floor_obs,
            self_pos=(float(end.cell[0]), float(end.cell[1]), end.cell[2]),
            self_battery=drone.battery - end.energy,
            self_bundle_size=end.size,
        )

    def _append(self, drone: Drone, task: Task, award: Award) -> None:
        """Put a task behind the drone's current work (ADR 0017 §5).

        Held as ASSIGNED, so no one else bids on it and the dashboard shows it
        taken. `assigned_tick` waits for the drone to start towards it, so wait
        time still means "until a drone set off", as it does under greedy.
        """
        task.status = TaskStatus.ASSIGNED
        task.assigned_drone_id = drone.id
        task.assigned_tick = None
        task.claim_value = award.value
        drone.bundle.append(task.id)
        self.state.bundle_appends += 1

    def _release_tail(self, drone: Drone, start: int = 1) -> None:
        """Reopen the drone's bundle from position `start` on, and drop it."""
        for task_id in drone.bundle[start:]:
            task = self.state.tasks.get(task_id)
            if (
                task is not None
                and task.status == TaskStatus.ASSIGNED
                and task.assigned_drone_id == drone.id
            ):
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                task.assigned_tick = None
        del drone.bundle[start:]

    def _soft_tail_holder(self, task: Task) -> Drone | None:
        """The drone holding this task in a replanned tail, or None.

        A replanned tail is a plan (ADR 0017 §5), so preemption may still take
        an urgent task from one. A firm tail is a promise and may not.
        """
        if not self.bundling or self.firm_tails or task.status != TaskStatus.ASSIGNED:
            return None
        holder = self.state.drones.get(task.assigned_drone_id or "")
        if holder is None or holder.current_task_id == task.id or task.id not in holder.bundle:
            return None
        return holder

    def _promote(self, drone: Drone, tail: list[str]) -> None:
        """Start the next bundle task now, with no auction between (ADR 0017 §5)."""
        for i, task_id in enumerate(tail):
            task = self.state.tasks.get(task_id)
            if (
                task is None
                or task.status != TaskStatus.ASSIGNED
                or task.assigned_drone_id != drone.id
            ):
                continue
            path = self._fly_route(drone, task.cell)
            if path is None:
                task.status = TaskStatus.OPEN
                task.assigned_drone_id = None
                continue
            task.assigned_tick = self.state.tick
            drone.claim_value = task.claim_value
            drone.claim_tick = self.state.tick
            drone.claim_distance = drone.distance_travelled
            drone.current_task_id = task.id
            drone.bundle = [task.id, *tail[i + 1:]]
            drone.state = DroneState.MOVING
            drone.grid_rev_seen = self.grid.revision
            drone_mod.assign_path(drone, path.cells)
            self._reserve_now(drone)
            self.state.bundle_promotions += 1
            return

    def _assign(self, award: Award) -> None:
        drone = self.state.drones[award.drone_id]
        task = self.state.tasks[award.task_id]

        # The reserve (ADR 0011): routine work may not take the last free
        # drones. The task stays open for the next round; urgent work is exempt.
        reserve = self.commitment.reserve
        if reserve and not self._is_urgent(task):
            # Only the drones this one can hear count towards the reserve.
            heard = self.topology.members(drone.id) if self.topology is not None else None
            free = sum(
                1
                for d in self.state.drones.values()
                if d.state == DroneState.IDLE
                and d.current_task_id is None
                and (heard is None or d.id in heard)
            )
            if free - 1 < reserve:
                return

        path = self._fly_route(drone, task.cell)
        if path is None:
            # The world changed between bidding and assignment. Leave it open.
            return

        if self._ground_knows(drone):
            task.status = TaskStatus.ASSIGNED
            task.assigned_drone_id = drone.id
            task.assigned_tick = self.state.tick
            task.claim_value = award.value
        elif self.topology is not None:
            # Out of ground contact the award is news to this component only;
            # ground learns of it when the drone next reaches it (ADR 0013 4).
            self._comp_open.get(self.topology.index[drone.id], set()).discard(task.id)
        drone.claim_value = award.value
        drone.claim_tick = self.state.tick
        drone.claim_distance = drone.distance_travelled

        drone.staging = None  # a repositioning drone drops it the moment it wins
        drone.current_task_id = task.id
        drone.bundle = [task.id]
        drone.state = DroneState.MOVING
        drone.grid_rev_seen = self.grid.revision
        drone_mod.assign_path(drone, path.cells)
        self._reserve_now(drone)

    def _is_urgent(self, task: Task) -> bool:
        return anomalies_mod.is_open(self.state, task.asset_id)

    def _ground_knows(self, drone: Drone) -> bool:
        """Whether ground hears this drone this tick. Always, with comms off."""
        return self.topology is None or self.topology.ground_knows(drone.id)

    def _knows_open(self, drone: Drone, task: Task) -> bool:
        """Whether this drone believes the task is open (ADR 0013 2)."""
        if self.topology is None or self.topology.ground_knows(drone.id):
            return task.status == TaskStatus.OPEN
        idx = self.topology.index.get(drone.id)
        return idx is not None and task.id in self._comp_open.get(idx, ())

    def _step_commitment(self) -> None:
        """Re-decide the fleet's commitment settings (ADR 0011)."""
        ctx = self.commitment_context()
        if ctx is not None:
            self.commitment = self.commitment_policy.decide(ctx)

    def commitment_context(self) -> CommitmentContext | None:
        """The context for this tick's commitment decision, or None between decisions.

        Call once per tick, at step 2b: it also ages the recharge window.
        """
        window = self.config.commitment.recharge_window
        while self._recharge_ticks and self._recharge_ticks[0] <= self.state.tick - window:
            self._recharge_ticks.popleft()
        if self.state.tick % self.config.commitment.decision_every != 1:
            return None  # tick 1 is the first decision, then every decision_every
        open_tasks = [t for t in self.state.tasks.values() if t.status == TaskStatus.OPEN]
        return CommitmentContext(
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

    def _step_preempt(self) -> None:
        """Pull a drone off routine work for an urgent task nobody idle took.

        Runs after the auction, so idle drones always get the first chance. The
        sortie floor is checked before the drone is taken, exactly as for a bid.
        """
        if not self.commitment.preempt:
            return
        min_severity = self.config.commitment.preempt_min_severity
        for task in list(self.state.tasks.values()):
            # Held in a replanned bundle tail: nobody has set off for it yet.
            holder = self._soft_tail_holder(task)
            if holder is None and task.status != TaskStatus.OPEN and not any(
                task.id in known for known in self._comp_open.values()
            ):
                continue  # nobody believes it open (with comms off: not OPEN)
            if not self._is_urgent(task):
                continue
            # Still urgent below the bar (bids and the reserve treat it so); it
            # just does not justify dropping someone's routine work.
            if min_severity > 0.0 and (
                anomalies_mod.open_severity(self.state, task.asset_id) < min_severity
            ):
                continue
            best: Drone | None = None
            best_cost = 0.0
            for drone in self.state.drones.values():
                if drone.state != DroneState.MOVING or drone.current_task_id is None:
                    continue
                if holder is None and not self._knows_open(drone, task):
                    continue  # it cannot be pulled for a task it never heard of
                current = self.state.tasks.get(drone.current_task_id)
                if current is None or self._is_urgent(current):
                    continue  # never drop urgent work for other urgent work
                path = self.planner.plan(drone.cell, task.cell)
                if path is None:
                    continue
                energy = self.safety.sortie_energy(path.flight_cost, task.inspection_duration)
                if not self.safety.check_sortie(drone.battery, energy).allowed:
                    continue
                if best is None or path.flight_cost < best_cost:
                    best, best_cost = drone, path.flight_cost
            if best is None:
                continue
            if self.commitment.price_holds:
                # Pull only if the drone, hold included, gets there before the
                # soonest busy drone could; otherwise the hold buys nothing.
                arrival = self.decommit_cost + best_cost / self.config.drones.speed
                if arrival >= self._soonest_free(task, best.id):
                    continue
            if holder is not None:
                # Out of the holder's tail, with everything after it: those were
                # priced from this task's end.
                self._release_tail(holder, holder.bundle.index(task.id))
            self._decommit(best, f"preempted for urgent {task.id}")
            # An urgent claim outranks any routine bid if a conflict comes to light.
            self._assign(Award(task_id=task.id, drone_id=best.id, value=math.inf,
                               components={"preempted": 1.0}))
            self.state.preemptions += 1

    def _decommit(self, drone: Drone, reason: str) -> None:
        """Take a drone off the task it is flying to, and count the churn (ADR 0019 §D)."""
        self.state.reallocations += 1
        self.state.wasted_distance += drone.distance_travelled - drone.claim_distance
        self._hold(drone)
        self._abandon(drone, reason)

    def _hold(self, drone: Drone) -> None:
        """Charge a decommit's cost: the drone holds still for k ticks, this one included."""
        if self.decommit_cost:
            until = self.state.tick + self.decommit_cost
            # A re-hold only extends the hold; overlapping ticks are counted once.
            self.state.decommit_held_ticks += until - max(drone.held_until, self.state.tick)
            drone.held_until = until

    def _step_reauction(self) -> dict[str, _Held]:
        """After any completion, reopen every unstarted assignment (ADR 0019 §A).

        Before step 2c, so the released routes are not reserved this tick.
        Released quietly, with no event: a re-auction that hands the drone its
        own task back is not news, and `_settle_reauction` tells the two apart.
        """
        completed, self._completed_since_auction = self._completed_since_auction, False
        freed, self._freed_since_auction = self._freed_since_auction, set()
        if not self.commitment.reauction:
            return {}
        topo = self.topology
        if topo is None:
            if not completed:
                return {}
            heard: set[int] = {0}
        else:
            # Only the components a freed drone is in heard of it (ADR 0020 §1).
            heard = {topo.index[d] for d in freed if d in topo.index}
            if not heard:
                return {}
        released: dict[str, _Held] = {}
        for drone in self.state.drones.values():
            if drone.state != DroneState.MOVING or drone.current_task_id is None:
                continue
            task = self.state.tasks.get(drone.current_task_id)
            idx = 0 if topo is None else topo.index.get(drone.id)
            if task is None or idx not in heard:
                continue
            if not self.commitment.reauction_urgent and self._is_urgent(task):
                continue  # urgent work is kept, as preemption and switching keep it
            if idx == 0:
                if task.status != TaskStatus.ASSIGNED:
                    continue  # work already under way is never dropped
                if topo is not None and task.assigned_drone_id != drone.id:
                    continue
            elif task.status == TaskStatus.CANCELLED:
                continue  # a cancel is heard fleet-wide (_auction_groups)
            else:
                # Out of ground contact the release is this component's news
                # only; ground's ledger waits for a sync (ADR 0020 §2).
                self._comp_open.setdefault(idx, set()).add(task.id)
            released[drone.id] = _Held(
                task_id=task.id,
                assigned_tick=task.assigned_tick,
                claim_tick=drone.claim_tick,
                claim_distance=drone.claim_distance,
                flown=drone.distance_travelled - drone.claim_distance,
            )
            self._release(drone, task.id)
            drone_mod.clear_task(drone)
            drone.state = DroneState.IDLE
        return released

    def _settle_reauction(self, released: dict[str, _Held]) -> None:
        """Count a released drone as churn only if the re-auction changed its task.

        One that won its own task back keeps its original claim and assignment
        times, so a re-auction that changes nothing changes no latency metric.
        """
        # Read before any handover is noted: a released drone may already have
        # won someone else's task, and its own chain must survive that.
        notes = dict(self._supersedes)
        for drone_id, held in released.items():
            drone = self.state.drones[drone_id]
            if drone.current_task_id == held.task_id:
                task = self.state.tasks[held.task_id]
                task.assigned_tick = held.assigned_tick
                drone.claim_tick = held.claim_tick
                drone.claim_distance = held.claim_distance
                continue
            self.state.reallocations += 1
            self.state.wasted_distance += held.flown
            self._hold(drone)
            if not self._ground_knows(drone):
                self._hand_over(drone_id, held.task_id, notes)
            self.state.event_log.append(
                Event(
                    tick=self.state.tick,
                    kind=EventKind.TASK_ABANDONED,
                    text=f"{drone_id} re-auctioned off {held.task_id}",
                    severity="warning",
                )
            )

    def _hand_over(
        self, old: str, task_id: str, notes: dict[str, tuple[str, frozenset[str]]]
    ) -> None:
        """Note who took `task_id` from `old` out of contact, for ground (ADR 0020 §3)."""
        topo = self.topology
        assert topo is not None
        here = topo.index.get(old)
        # Same component only: a drone elsewhere holding it is a real conflict.
        winner = next(
            (d.id for d in self.state.drones.values()
             if d.current_task_id == task_id and d.id != old and topo.index.get(d.id) == here),
            None,
        )
        if winner is None:
            return  # nobody won it; ground reopens it when `old` syncs
        prior = notes.get(old)
        chain = prior[1] if prior is not None and prior[0] == task_id else frozenset()
        self._supersedes[winner] = (task_id, chain | {old})

    def _step_switch(self) -> None:
        """Opportunism: drop routine work for a newly announced task that bids clearly better.

        Triggered by announcements, as in a contract-net market and in
        Østergaard et al.'s robots reacting to a new emergency: a task that
        became open since the last step (new, or reopened) is offered to every
        drone flying to routine work. Re-pricing every open task every tick was
        30x the cost of a firm run for little extra, since a task already open
        last tick was already compared.

        Every bid goes through `_price`, so the floor still comes before the
        policy. Urgent work is never dropped, as for preemption. Switches are
        granted largest gain first, one per drone and per task, so the outcome
        does not depend on drone order.
        """
        margin = self.commitment.switch_margin
        if margin is None:
            return
        now_open = {t.id for t in self.state.tasks.values() if t.status == TaskStatus.OPEN}
        announced, self._open_seen = now_open - self._open_seen, now_open
        open_tasks = [self.state.tasks[i] for i in sorted(announced)]
        if not open_tasks:
            return
        offers: list[tuple[float, str, Bid]] = []
        for drone in self.state.drones.values():
            if drone.state != DroneState.MOVING or drone.current_task_id is None:
                continue
            if drone.in_service_until is not None:
                continue
            current = self.state.tasks.get(drone.current_task_id)
            if current is None or current.status != TaskStatus.ASSIGNED:
                continue
            if self._is_urgent(current):
                continue
            obs = build_observation(self.state, drone, self.grid.revision)
            now = self._price(drone, current, obs, obs, drone.cell, False)
            if now is None:
                continue
            bar = now.value + margin * abs(now.value)
            best: Bid | None = None
            for task in open_tasks:
                bid = self._price(drone, task, obs, obs, drone.cell, False)
                if bid is not None and bid.value > bar and (best is None or bid.value > best.value):
                    best = bid
            if best is not None:
                offers.append((best.value - now.value, drone.id, best))

        offers.sort(key=lambda o: (-o[0], o[1]))
        moved: set[str] = set()
        taken: set[str] = set()
        for gain, drone_id, bid in offers:
            if drone_id in moved or bid.task_id in taken:
                continue
            moved.add(drone_id)
            taken.add(bid.task_id)
            drone = self.state.drones[drone_id]
            self._decommit(drone, f"switched to {bid.task_id}")
            self._assign(Award(task_id=bid.task_id, drone_id=drone_id, value=bid.value,
                               components={**bid.components, "switched": gain}))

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

            path = self._fly_route(drone, target)
            if path is None and repositioning:
                drone_mod.stop_reposition(drone)  # nothing to abandon; wait here
                continue
            if path is None:
                # Goal became unreachable: release the task for re-auction.
                self._abandon(drone, "unreachable after map change")
                continue
            drone_mod.assign_path(drone, path.cells)
            self._reserve_now(drone)

    def _target_cell(self, drone: Drone) -> tuple[int, int, int] | None:
        if drone.state == DroneState.RETURNING:
            return drone.home_base
        if drone_mod.is_repositioning(drone):
            return drone.staging
        if drone.current_task_id is None:
            return None
        task = self.state.tasks.get(drone.current_task_id)
        return task.cell if task else None

    def _release(self, drone: Drone, task_id: str | None, beacon: bool = False) -> None:
        """Reopen a task this drone gives up, if ground can know it did.

        Out of contact, ground keeps believing the drone holds it until the next
        sync (ADR 0013). A grounded drone's crash beacon (`beacon`) reaches
        ground regardless; otherwise its claim would block the task forever.
        """
        if task_id is not None and task_id == drone.current_task_id:
            # Giving up the current task gives up the bundle behind it: every
            # later task was priced from this one's end (ADR 0017 §5).
            self._release_tail(drone)
        if task_id is None:
            return
        task = self.state.tasks.get(task_id)
        if task is None or task.status not in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
            return
        if self.topology is not None:
            if task.assigned_drone_id != drone.id:
                return
            if not (beacon or self.topology.ground_knows(drone.id)):
                return
        task.status = TaskStatus.OPEN
        task.assigned_drone_id = None
        task.assigned_tick = None

    def _abandon(self, drone: Drone, reason: str) -> None:
        task_id = drone.current_task_id
        self._release(drone, task_id)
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
                self._lost_link.discard(drone.id)
        if self.topology is not None:
            allowed = self._lost_link_return(allowed)

        every = self.config.idle.decision_every
        due = [d for d in allowed if self.state.tick % every == 0 or d.id in newly_idle]
        if not due:
            return

        fleet = self._fleet_energy()
        due_ids = {d.id for d in due}
        # Staging cells already claimed by drones not deciding this tick.
        taken = {d.staging for d in drones if d.staging is not None and d.id not in due_ids}
        for drone in due:
            heard, open_count = self._comms_view(drone)
            ctx = IdleContext(
                observation=build_observation(
                    self.state, drone, self.grid.revision, heard, open_count
                ),
                fleet=fleet,
                repositioning=drone.staging is not None,
            )
            action = self.idle_policy.decide(ctx)
            if action == IdleAction.ANTICIPATE:
                self._anticipate(drone, taken)
            else:
                drone_mod.stop_reposition(drone)

    def _lost_link_return(self, idle: list[Drone]) -> list[Drone]:
        """Send idle drones that cannot hear of any work back towards contact.

        The lost-link procedure every real UAV autopilot has. Without it, a drone
        that finishes a job out of ground contact and knows of nothing else waits
        where it is until its battery reaches the dock threshold, hearing of no
        new work: 27 tasks open at ground beside 6 idle drones in `nominal` at
        R = 25 (Finding 29). An operational rule, not a policy choice, so it runs
        after the reposition floor and before the idle policy, like the floor;
        the drone stays IDLE and biddable on the way. Returns the drones left for
        the idle policy.
        """
        topo = self.topology
        assert topo is not None
        rest: list[Drone] = []
        for drone in idle:
            idx = topo.index.get(drone.id)
            stranded = (
                idx is not None and idx != 0 and not self._comp_open.get(idx)
            )
            if not stranded:
                if drone.id in self._lost_link:
                    self._lost_link.discard(drone.id)
                    drone_mod.stop_reposition(drone)  # back in touch: policy decides
                rest.append(drone)
                continue
            target = min(
                (b.cell for b in self.state.base_stations),
                key=lambda c: (math.hypot(drone.pos[0] - c[0], drone.pos[1] - c[1]), c),
            )
            if drone.id in self._lost_link and drone.staging == target:
                continue  # already on its way
            path = self._fly_route(drone, target)
            if path is None:
                rest.append(drone)
                continue
            drone.grid_rev_seen = self.grid.revision
            drone_mod.start_reposition(drone, target, path.cells)
            self._reserve_now(drone)
            self._lost_link.add(drone.id)
        return rest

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
        path = self._fly_route(drone, asset.cell)
        if path is None:
            drone_mod.stop_reposition(drone)
            return
        drone.grid_rev_seen = self.grid.revision
        drone_mod.start_reposition(drone, asset.cell, path.cells)
        self._reserve_now(drone)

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

    # -- manager task edits (dashboard only) ---------------------------------

    def cancellable(self, task_id: str) -> str | None:
        """Why this task cannot be cancelled now, or None if it can.

        A verification task is part of a trust cross-check (ADR 0012), so
        cancelling it would leave the check half done. A task held out of ground
        contact cannot be recalled: the drone would never hear of it.
        """
        task = self.state.tasks.get(task_id)
        if task is None:
            return "not_found"
        if task.status not in (TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
            return "not_live"
        if task.origin == "verify":
            return "verification_task"
        holder = task.assigned_drone_id
        topo = self.topology
        if holder is not None and topo is not None and not topo.ground_knows(holder):
            return "holder_out_of_contact"
        return None

    def cancel_task(self, task_id: str) -> bool:
        """The manager drops a live task: its holder lets go and the asset is snoozed.

        Snoozed, because otherwise the asset's info value would make a new task
        next tick and the cancel would undo itself. Re-checked here because the
        command lands at the next tick boundary, after the ack.
        """
        if self.cancellable(task_id) is not None:
            return False
        task = self.state.tasks[task_id]
        for drone in self.state.drones.values():
            if drone.current_task_id == task_id:
                self._abandon(drone, "cancelled by manager")
            elif task_id in drone.bundle:
                drone.bundle.remove(task_id)
        task.status = TaskStatus.CANCELLED
        task.assigned_drone_id = None
        task.assigned_tick = None
        self.state.snoozed_until[task.asset_id] = (
            self.state.tick + self.config.tasks.cancel_snooze_ticks
        )
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.TASK_CANCELLED,
                text=f"{task_id} cancelled by manager; {task.asset_id} snoozed "
                f"{self.config.tasks.cancel_snooze_ticks} ticks",
            )
        )
        return True

    def set_task_priority(self, task_id: str, priority: int) -> bool:
        """The manager re-prioritises a live task.

        Region select cannot do this: its priority waits in `pending_priority`
        for the *next* task on the asset, and a live task blocks that. Like a
        region flag, the priority also enters as information (an uncertainty
        injection on the asset), so it is the same kind of signal.
        """
        task = self.state.tasks.get(task_id)
        if task is None or task.status not in (
            TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS
        ):
            return False
        task.priority = max(1, min(5, priority))
        asset = self.state.assets.get(task.asset_id)
        if asset is not None:
            assets_mod.inject_information(
                asset, self.config.tasks.priority_injection[task.priority - 1]
            )
        self.state.event_log.append(
            Event(
                tick=self.state.tick,
                kind=EventKind.MANAGER_PRIORITY,
                text=f"{task_id} set to priority {task.priority}",
                severity="warning" if task.priority >= 4 else "info",
            )
        )
        return True

    # -- reservations (ADR 0014) --------------------------------------------

    def reserving(self) -> bool:
        """Whether routes are reserved: on, with a window to reserve in (ADR 0014)."""
        cfg = self.config.reservations
        return cfg.enabled and cfg.window_ticks > 0

    def _visible(self, drone: Drone) -> frozenset[str] | None:
        """Whose reservations this drone hears: its comms component, or everyone."""
        return self.topology.members(drone.id) if self.topology is not None else None

    def _fly_route(self, drone: Drone, goal: Cell) -> Route | None:
        """The route a drone will actually fly to `goal`, from where it is now.

        Reservations off, this is the plain route, exactly as before. On, it is
        the windowed reserved route, and when none exists the plain one: the
        table may cost a detour or a hover but never refuses a flight, so it can
        never block a return home (ADR 0014 §5). A returning drone may detour
        but not hover, so waiting cannot eat into the battery it is going home
        to save.
        """
        plain = self.planner.plan(drone.cell, goal)
        if plain is None or not self.reserving():
            return plain
        cfg = self.config.reservations
        timed = self.planner.plan_timed(
            drone.cell,
            goal,
            drone_id=drone.id,
            # Positions now are where tick - 1 left them; this tick's movement
            # fills slot tick - 1. See _step_reservations.
            start_time=self.state.tick - 1,
            speed=drone.speed,
            window=cfg.window_ticks,
            max_waits=0 if drone.state == DroneState.RETURNING else cfg.max_wait_ticks,
            wait_cost=cfg.wait_cost,
            visible=self._visible(drone),
            exempt=self._pads,
        )
        if timed is None:
            self.state.reservation_failures += 1
            return plain
        self.state.reservation_detour += max(0.0, timed.flight_cost - plain.flight_cost)
        previous: Cell = drone.cell
        for cell in timed.cells:
            if cell == previous:
                self.state.reservation_waits += 1
            previous = cell
        return timed

    def _claims(
        self, drone: Drone, now: int, horizon: int
    ) -> tuple[set[tuple[Cell, int]], set[tuple[Cell, int]]]:
        """(route, hold): the (cell, slot) pairs a drone occupies before `horizon`.

        A drone on the ground claims nothing. One with route left claims along
        it (`route`), then holds the cell it ends in, where it will inspect or
        hover (`hold`). One inspecting or hovering holds its cell for the rest of
        the window. The split matters for replanning: a clash on the route can be
        flown around, a clash on the destination cannot.
        """
        route: set[tuple[Cell, int]] = set()
        if not is_airborne(drone, self.separation.pads):
            return route, set()
        end = drone.cell
        hold_from = now
        until = horizon
        if drone.state == DroneState.INSPECTING:
            until = min(horizon, now + max(1, drone.inspect_ticks_left))
        elif drone.path_index < len(drone.path):
            remaining = drone.path[drone.path_index :]
            route = route_slots(
                drone.pos,
                remaining,
                now,
                drone.speed,
                horizon,
                previous=drone_mod.previous_waypoint(drone),
                wait_left=drone.wait_left,
                ticks_per_layer=self.ticks_per_layer,
                alt=drone.alt,
            )
            route = {(c, s) for c, s in route if c not in self._pads}
            if drone.state == DroneState.RETURNING:
                return route, set()  # it lands on a pad, which is never held
            end = remaining[-1]
            hold_from = max((slot for c, slot in route if c == end), default=horizon)
        if end in self._pads:
            return route, set()
        return route, {(end, slot) for slot in range(hold_from, until)}

    def _publish(self, drone: Drone, now: int, horizon: int) -> None:
        self.reservations.release_drone(drone.id)
        route, hold = self._claims(drone, now, horizon)
        claims = route | hold
        if self.config.reservations.halo:
            claims = self._with_halo(claims)
        for cell, slot in claims:
            self.reservations.reserve(cell, slot, drone.id)

    def _with_halo(self, claims: set[tuple[Cell, int]]) -> set[tuple[Cell, int]]:
        """Claims plus the 8 cells around each, on the same layer (ADR 0016 §9).

        Only what a drone publishes grows; its own clash check still uses its
        bare route, so it is kept a cell away from others, not from itself.
        """
        grid = self.grid
        out = set(claims)
        for (x, y, layer), slot in claims:
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    cell = (x + dx, y + dy, layer)
                    if cell not in self._pads and grid.in_bounds(cell):
                        out.add((cell, slot))
        return out

    def _reserve_now(self, drone: Drone) -> None:
        """Publish a drone's claims at once, so drones planning later this tick see them."""
        if not self.reserving():
            return
        now = self.state.tick - 1
        self._publish(drone, now, now + self.config.reservations.window_ticks)

    def _step_reservations(self) -> None:
        """Roll every drone's claims forward one tick, and replan any that clash.

        Slot k is the motion of tick k + 1, so at this point in tick T (before
        movement) the drones stand at time T - 1. Drones go in id order. Each
        drops its old claims and recomputes them over the window. If they now
        clash with a claim it can see (the window grew into someone's route, or
        a drone it could not hear has come into its component), it replans
        around them. That makes priority first come, first served: whoever held
        a slot first keeps it. Off, this does nothing at all.
        """
        if not self.reserving():
            return
        table = self.reservations
        now = self.state.tick - 1
        horizon = now + self.config.reservations.window_ticks
        table.expire_before(now)
        for drone_id in sorted(self.state.drones):
            drone = self.state.drones[drone_id]
            table.release_drone(drone_id)
            route, _ = self._claims(drone, now, horizon)
            visible = self._visible(drone)
            # A claim on the destination cannot be flown around (someone is
            # hovering on the asset), so only clashes on the way count.
            goal = drone.path[-1] if drone.path else None
            if any(
                c != goal and not table.is_free(c, s, drone_id, visible) for c, s in route
            ):
                target = self._target_cell(drone) or drone.path[-1]
                counters = (
                    self.state.reservation_failures,
                    self.state.reservation_detour,
                    self.state.reservation_waits,
                )
                path = self._fly_route(drone, target)
                # Only a different route counts. If the search found nothing
                # better, the drone keeps its route rather than replanning the
                # same one every tick, and the attempt is not counted.
                if path is not None and path.cells != drone.path[drone.path_index :]:
                    drone_mod.assign_path(drone, path.cells)
                    self.state.reservation_replans += 1
                else:
                    (
                        self.state.reservation_failures,
                        self.state.reservation_detour,
                        self.state.reservation_waits,
                    ) = counters
            self._publish(drone, now, horizon)
        self.state.reservation_entries += len(table)

    def _step_separation(self) -> None:
        """Score this tick's motion for loss of separation. Read-only."""
        topo = self.topology
        self.separation.observe(
            self.state, self._pos_before, topo.index.get if topo is not None else None
        )

    def _step_movement(self, dt: float) -> None:
        spacing = self.separation.spacing
        self._pos_before = {
            d.id: (d.pos[0], d.pos[1], d.alt * spacing) for d in self.state.drones.values()
        }
        tick = self.state.tick
        for drone in self.state.drones.values():
            # A decommit's hold (item 18). Never delays a safety return.
            if drone.held_until > tick and drone.state != DroneState.RETURNING:
                continue
            arrived = drone_mod.advance(drone, dt, self.config.drones, self.ticks_per_layer)
            if arrived and drone_mod.is_repositioning(drone):
                drone_mod.stop_reposition(drone)  # there: hold until the next decision
        if self.grid.layers >= 3:
            self._count_cruise()

    def _count_cruise(self) -> None:
        """Level distance flown on cruise layers, and how much against their direction.

        The heading rule is a cost, so A* breaks it when obeying costs more;
        this is how often (ADR 0016 §4, `rule_breaks`).
        """
        for drone in self.state.drones.values():
            layer = drone.pos[2]
            before = self._pos_before[drone.id]
            if layer == 0 or drone.alt != layer:
                continue
            dx = drone.pos[0] - before[0]
            moved = math.hypot(dx, drone.pos[1] - before[1])
            self.state.cruise_distance += moved
            if (layer % 2 == 1 and dx < 0) or (layer % 2 == 0 and dx > 0):
                self.state.against_rule_distance += moved

    def _step_execution(self) -> None:
        for drone in self.state.drones.values():
            if drone.state == DroneState.MOVING:
                task = (
                    self.state.tasks.get(drone.current_task_id)
                    if drone.current_task_id
                    else None
                )
                if task is not None and drone_mod.is_at(drone, task.cell):
                    if self.topology is None or (
                        self.topology.ground_knows(drone.id)
                        and task.assigned_drone_id == drone.id
                    ):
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
            self._release_tail(drone)
            drone_mod.clear_task(drone)
            drone.state = DroneState.IDLE
            return
        tail = drone.bundle[1:]  # empty unless bundles are on (ADR 0017)
        self._freed_since_auction.add(drone.id)

        asset = self.state.assets.get(task.asset_id)
        report = self._sense(drone, task) if asset is not None else None
        if not self._ground_knows(drone):
            # Done, but ground hears of it only on reconnect (ADR 0013 5). The
            # drone is free now; the belief reset waits for the report.
            drone.pending_reports.append(
                PendingReport(task.id, self.state.tick, report, drone.claim_tick)
            )
            drone.tasks_completed += 1
            drone_mod.clear_task(drone)
            drone.state = DroneState.IDLE
            return

        resolved = self._apply_report(drone.id, task, report, self.state.tick)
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
        if tail:
            self._promote(drone, tail)

    def _apply_report(
        self,
        drone_id: str,
        task: Task,
        report: bool | float | None,
        done_tick: int,
        claim_tick: int | None = None,
        late: bool = False,
    ) -> float:
        """Ground learns of an inspection: belief, anomalies, cross-check, task.

        Called at completion when ground hears the drone, otherwise on delivery
        (`late`). Returns the uncertainty resolved.
        """
        asset = self.state.assets.get(task.asset_id)
        duplicate = task.status == TaskStatus.DONE
        if duplicate:
            # Someone else's report got there first: the work was wasted.
            self.state.duplicate_inspections += 1
        elif asset is not None and report is not None:
            self._settle(task, drone_id, report)
        resolved = self._record_belief(asset, done_tick) if asset is not None else 0.0
        if asset is not None:
            anomalies_mod.resolve(self.state, asset.id, done_tick)
        if duplicate:
            return resolved
        if late:
            # Credit whoever actually did it; ground may have believed it open
            # or held by a drone that lost the race.
            task.assigned_drone_id = drone_id
            task.assigned_tick = claim_tick
        task.status = TaskStatus.DONE
        task.completed_tick = done_tick
        self._completed_since_auction = True
        return resolved

    def _record_belief(self, asset: Asset, done_tick: int) -> float:
        """Reset the asset's belief to what an inspection at `done_tick` implies."""
        now = self.state.tick
        if done_tick == now:
            return assets_mod.record_inspection(asset, now)
        if asset.last_inspected_tick is not None and asset.last_inspected_tick >= done_tick:
            return 0.0  # a newer inspection is already counted
        if any(
            r.asset_id == asset.id and r.resolved_tick is None and r.tick > done_tick
            for r in self.state.anomalies
        ):
            return 0.0  # an alert raised since is newer news than this report
        resolved = asset.uncertainty
        asset.uncertainty = min(1.0, asset.uncertainty_rate * (now - done_tick))
        asset.last_inspected_tick = done_tick
        return resolved - asset.uncertainty

    def _sense(self, drone: Drone, task: Task) -> bool | float:
        """Draw this inspection's result now, whenever it reaches ground (ADR 0012)."""
        cfg = self.config.trust
        if cfg.sensing == "reading":
            return trust_mod.read(
                self.state, drone, task.asset_id, self.sense_rng, cfg, self.config.seed
            )
        return trust_mod.inspect(self.state, drone, task.asset_id, self.sense_rng, cfg)

    def _settle(self, task: Task, drone_id: str, report: bool | float) -> None:
        """Run the cross-check this inspection belongs to (ADR 0012)."""
        cfg = self.config.trust
        reports = self.state.crosschecks.get(task.asset_id)
        if reports is None:
            inspector = self.state.drones[drone_id]
            if not trust_mod.should_crosscheck(self.config.seed, task.id, cfg, inspector):
                self._repair_if_found(task.asset_id)
                return
            reports = self.state.crosschecks[task.asset_id] = []
        reports.append((drone_id, report))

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
            self.state.climb_ticks += drone.climb_ticks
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
        self._release(drone, task_id, beacon=True)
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
        self._release(drone, task_id)

        if reason in ("low_battery", "recharge"):
            self._last_recall_tick = self.state.tick
            self._recharge_ticks.append(self.state.tick)
        drone_mod.clear_task(drone)
        drone.state = DroneState.RETURNING
        path = self._fly_route(drone, drone.home_base)
        drone_mod.assign_path(drone, path.cells if path else [])
        self._reserve_now(drone)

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
    parser.add_argument("--auction", choices=sorted(auction.RESOLVERS), default="greedy")
    parser.add_argument("--out", type=Path, default=None, help="write CSVs to this directory")
    args = parser.parse_args()

    config = SimConfig(seed=args.seed, auction=AuctionConfig(resolver=args.auction))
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
    label = policy_label(policy, idle_policy, commitment_policy, args.auction)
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
