"""Core domain types.

INVARIANT: this module imports nothing from its siblings. It is the bottom of
the dependency graph -- grid, planner, bidding, sim all import from here and
never the reverse. Keep it pure data: no simulation logic lives here.

Enums are StrEnum so they serialise straight to JSON without a custom encoder.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Literal

# (x, y, layer). layer is always 0 until Step 6 turns on 2.5D altitude; it is
# in the type from day one so the altitude phase is additive, not a refactor.
Cell = tuple[int, int, int]


class DroneState(StrEnum):
    IDLE = "idle"
    MOVING = "moving"
    INSPECTING = "inspecting"
    RETURNING = "returning"
    CHARGING = "charging"
    GROUNDED = "grounded"  # battery hit zero -- counts as a failure metric


class MaintenanceState(StrEnum):
    """What the manager sees about a drone's servicing (ADR 0012)."""

    OK = "ok"
    ALERTED = "alerted"  # flagged, still flying: servicing recommended, not done
    IN_SERVICE = "in_service"  # withdrawn by the maintenance pull


class TaskStatus(StrEnum):
    OPEN = "open"
    ASSIGNED = "assigned"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"  # by the manager; never in an experiment


class AssetType(StrEnum):
    BUILDING = "building"
    POWERLINE = "powerline"
    SUBSTATION = "substation"
    BRIDGE = "bridge"


class EventKind(StrEnum):
    TASK_CREATED = "task_created"
    TASK_ASSIGNED = "task_assigned"
    TASK_COMPLETED = "task_completed"
    TASK_ABANDONED = "task_abandoned"
    MANAGER_PRIORITY = "manager_priority"
    NO_FLY_ZONE_ADDED = "no_fly_zone_added"
    NO_FLY_ZONE_REMOVED = "no_fly_zone_removed"
    DRONE_GROUNDED = "drone_grounded"
    DRONE_RETURNING = "drone_returning"
    WEATHER_HOLD = "weather_hold"
    STRESS_INJECTED = "stress_injected"
    ANOMALY_DETECTED = "anomaly_detected"
    MAINTENANCE_ALERT = "maintenance_alert"  # Step 8 (trust)
    TASK_CANCELLED = "task_cancelled"


# "verify": a second (or tie-breaking third) inspection for a cross-check (ADR 0012).
TaskOrigin = Literal["auto", "manager", "stress", "verify"]


@dataclass
class Drone:
    """One UAV. Mutable -- the sim advances these in place each tick."""

    id: str
    pos: tuple[float, float, int]  # continuous x,y + discrete layer
    home_base: Cell
    state: DroneState = DroneState.IDLE
    # Continuous altitude in layers (ADR 0016 §2). Equal to pos[2] except while
    # climbing or descending, when pos[2] is the layer it left. Always 0 when flat.
    alt: float = 0.0
    # Ticks spent climbing this tick, so the battery step can charge drain_climb.
    climb_ticks: float = 0.0
    battery: float = 100.0

    # Reliability score from cross-checked inspections (ADR 0012). Stays at 1.0
    # unless trust updates are enabled; a live term in the bid formulas.
    trust: float = 1.0
    # Ground truth the fleet cannot see: when this drone's sensor degraded.
    faulty_since: int | None = None
    # Withdrawn for servicing until this tick (maintenance pull, ADR 0012).
    in_service_until: int | None = None
    # An alert stands until servicing clears it. Without the maintenance pull
    # nothing ever services the drone, so it stays flagged: the manager has an
    # open recommendation even if trust later drifts back over the threshold.
    alert_open: bool = False
    # Holds still until this tick after a decommit (`commitment.decommit_cost_ticks`).
    held_until: int = 0

    speed: float = 0.8
    heading: float = 0.0  # degrees, derived from movement; for the map icon

    current_task_id: str | None = None
    # BUNDLE SEAM (Step 6): len <= 1 until CBBA bundle construction lands.
    bundle: list[str] = field(default_factory=list)

    path: list[Cell] = field(default_factory=list)
    path_index: int = 0
    path_rev: int = 0  # bumped on replan; lets the client cache paths
    # Ticks of hover left on the current wait waypoint (ADR 0014): a waypoint
    # repeating the previous one means "hold here one tick". Only reservations
    # produce those, so with them off this stays 0.
    wait_left: float = 0.0
    # The cell the current path was planned from. Fixed at assignment, so whether
    # the first waypoint is a hover never depends on where rounding puts the drone.
    path_origin: Cell | None = None
    grid_rev_seen: int = 0  # last grid revision this drone planned against

    # Where an IDLE drone is repositioning to, chosen by the idle policy (ADR
    # 0009). None = holding. The drone stays IDLE, and so biddable, throughout:
    # repositioning is a way of waiting, never a commitment.
    staging: Cell | None = None

    # The claim this drone is pursuing, as it would announce it (ADR 0013):
    # winning bid, when it won, and odometer then. Lets ground settle a conflict
    # it learns of late, and price the flight wasted when a claim loses.
    claim_value: float = 0.0
    claim_tick: int | None = None
    claim_distance: float = 0.0
    # Inspections finished out of ground contact, delivered on reconnect.
    pending_reports: list[PendingReport] = field(default_factory=list)

    # Cumulative counters -- these feed the metrics CSV and the detail popup.
    flight_time_s: float = 0.0
    tasks_completed: int = 0
    distance_travelled: float = 0.0
    reposition_distance: float = 0.0  # the part of distance_travelled flown idle
    energy_used: float = 0.0

    inspect_ticks_left: int = 0

    @property
    def cell(self) -> Cell:
        """Discrete cell the drone currently occupies."""
        return (int(round(self.pos[0])), int(round(self.pos[1])), self.pos[2])

    def is_available_to_bid(self) -> bool:
        """Whether this drone can take on new work at all.

        Deliberately not a safety check -- SafetyFloor owns those. This is just
        "is it free", so the auction can skip busy drones cheaply.
        """
        return self.state in (DroneState.IDLE, DroneState.CHARGING)


@dataclass(frozen=True)
class PendingReport:
    """An inspection done but not yet known to ground (ADR 0013).

    `report` is the sensed result (ADR 0012), drawn when the inspection
    happened so the sensing stream's order does not depend on comms.
    """

    task_id: str
    tick: int
    report: bool | float | None
    claim_tick: int | None


@dataclass
class Asset:
    """A piece of infrastructure. Persistent; spawns many tasks over its life.

    `uncertainty` is the active-sensing belief state and the heart of the
    information-value framing: it grows with time since last inspection and is
    reset by a completed inspection. Every information source -- sensor, peer
    report, manager priority -- feeds it through inject_information() in
    assets.py. One mechanism, no overrides.
    """

    id: str
    type: AssetType
    cell: Cell
    criticality: float  # 0..1, static importance of this asset
    uncertainty: float  # 0..1, belief gap -- grows until inspected
    uncertainty_rate: float  # per-tick growth
    last_inspected_tick: int | None = None
    requires_close_inspection: bool = False

    # TRUST SEAM (Step 8): >1 means several drones must inspect independently
    # so their reports can be cross-validated.
    redundancy_required: int = 1

    # This asset's own task-generation threshold (ADR 0019 §B). None means the
    # config's `generation_threshold`, which is every world but the spread sweep.
    generation_threshold: float | None = None


@dataclass
class Task:
    """The auctionable unit. Distinct from Asset: one asset spawns many tasks."""

    id: str
    asset_id: str
    cell: Cell
    info_value: float  # snapshot at creation time
    priority: int = 0  # 0 = auto-generated, 1..5 = manager-injected
    status: TaskStatus = TaskStatus.OPEN
    assigned_drone_id: str | None = None
    created_tick: int = 0
    assigned_tick: int | None = None
    completed_tick: int | None = None
    inspection_duration: int = 40
    origin: TaskOrigin = "auto"  # tags every row in the metrics CSV
    # TRUST SEAM (Step 8): mirrors the asset's requirement so a bidder sees it in
    # the broadcast without reaching into Asset.
    redundancy_required: int = 1
    # Drones that already inspected the asset for this cross-check: a second
    # opinion has to be independent (ADR 0012).
    exclude_drones: list[str] = field(default_factory=list)
    # Ground's record of the assignee's winning bid, for conflicts (ADR 0013).
    claim_value: float = 0.0


@dataclass(frozen=True)
class Bid:
    """One drone's offer on one task.

    `components` is kept on every bid even though nothing reads it yet: it costs
    nothing now and later becomes both the dashboard's bid-explainability panel
    and the paper's interpretability section.
    """

    drone_id: str
    task_id: str
    value: float
    components: dict[str, float]
    path_cost: float
    feasible: bool = True
    reject_reason: str | None = None


@dataclass(frozen=True)
class Award:
    """A task-to-drone assignment produced by an auction round."""

    task_id: str
    drone_id: str
    value: float
    components: dict[str, float]
    runner_up_drone_id: str | None = None
    runner_up_value: float | None = None


@dataclass(frozen=True)
class NoFlyZone:
    """Manager-editable blocked region. Height-aware via blocked_layers."""

    id: str
    polygon_cells: list[tuple[int, int]]
    blocked_layers: list[int]
    label: str = ""
    created_tick: int = 0


@dataclass(frozen=True)
class BaseStation:
    """Charging dock. Also a guaranteed-comms point: a docked drone is synced."""

    id: str
    cell: Cell
    slots: int = 4


@dataclass
class AnomalyRecord:
    """One anomaly and when the fleet answered it.

    Kept so response time can be measured: mean task latency weights routine
    and urgent work equally and cannot see whether the fleet prioritised.
    """

    asset_id: str
    tick: int
    magnitude: float
    criticality: float
    resolved_tick: int | None = None  # next completed inspection of the asset


@dataclass
class ShockRecord:
    """A regional anomaly burst from the dashboard, kept to show its recovery.

    `commitment` is the policy in force when it hit, so two shocks under
    different settings can be compared on screen.
    """

    tick: int
    commitment: str
    anomalies: list[AnomalyRecord]


@dataclass
class DefectRecord:
    """A hidden fault on an asset that only an inspection can find (ADR 0012)."""

    asset_id: str
    tick: int
    criticality: float
    found_tick: int | None = None  # first inspection that reported it
    false_clears: int = 0  # inspections that missed it and reported "clear"
    repaired: bool = False  # found, and any cross-check on it settled


@dataclass
class MaintenanceRecord:
    """One maintenance alert, with the ground truth needed to score it."""

    drone_id: str
    tick: int
    faulty: bool  # was the drone actually faulty when flagged?


@dataclass(frozen=True)
class Event:
    """Something worth telling the manager about. Streamed to the dashboard."""

    tick: int
    kind: EventKind
    text: str
    severity: Literal["info", "warning", "critical"] = "info"


@dataclass
class WeatherState:
    """Current conditions. Seeded and scripted -- never a live API call."""

    wind_speed: float = 4.0
    is_severe: bool = False


@dataclass
class SimState:
    """The whole world at one instant.

    Single canonical state: decentralization is modelled by filtering what each
    drone is *allowed* to observe (see bidding/policy.py :: Observation), not by
    keeping ten divergent copies of the world. That choice is what makes the
    comms layer an additive change in Step 6 instead of a rewrite.
    """

    tick: int
    drones: dict[str, Drone]
    assets: dict[str, Asset]
    tasks: dict[str, Task]
    base_stations: list[BaseStation]
    weather: WeatherState
    paused: bool = False
    last_awards: list[Award] = field(default_factory=list)
    event_log: deque[Event] = field(default_factory=lambda: deque(maxlen=200))

    # Monotonic counters for id generation -- kept on state so a run stays
    # reproducible from the seed rather than depending on object addresses.
    next_task_seq: int = 0

    # asset_id -> manager priority awaiting a generated task. Manager intent
    # enters as an uncertainty injection (see tasks.inject_region_priority), but
    # the priority *level* has to survive until generation runs next tick.
    # Consumed and cleared when the task is created.
    pending_priority: dict[str, int] = field(default_factory=dict)
    # asset_id -> tick until which a manager cancel holds off new tasks on it.
    # Without it a cancelled task comes straight back next tick whenever the
    # asset's info value is still above the threshold. A manager flag overrides.
    snoozed_until: dict[str, int] = field(default_factory=dict)

    anomalies: list[AnomalyRecord] = field(default_factory=list)

    # Drones pulled off routine work for an urgent task (ADR 0011).
    preemptions: int = 0

    # The churn cost of any commitment mode (ADR 0019 §D): drones taken off a
    # task they were flying to, by preemption, a switch or a re-auction that
    # changed the outcome, and the cells they had flown towards it.
    reallocations: int = 0
    wasted_distance: float = 0.0
    # Ticks drones were held by decommits (`commitment.decommit_cost_ticks`).
    decommit_held_ticks: int = 0

    # Bundles (ADR 0017). Zero unless a bundle resolver is on. An append is a
    # task added behind a drone's current one; a promotion is a drone starting
    # its next bundle task straight after an inspection, with no auction between.
    bundle_appends: int = 0
    bundle_promotions: int = 0

    # Trust (ADR 0012). Fault onsets are ground truth for scoring alerts.
    defects: list[DefectRecord] = field(default_factory=list)
    maintenance_alerts: list[MaintenanceRecord] = field(default_factory=list)
    fault_onsets: dict[str, int] = field(default_factory=dict)
    # asset_id -> [(drone_id, saw_defect)] for cross-checks still in progress.
    # asset_id -> (drone_id, report): a bool under binary sensing, a reading otherwise.
    crosschecks: dict[str, list[tuple[str, bool | float]]] = field(default_factory=dict)
    verification_tasks: int = 0

    # Comms (ADR 0013). All zero while comms are off.
    comms_tx: dict[str, int] = field(
        default_factory=lambda: {"heartbeat": 0, "event": 0, "request": 0}
    )
    drone_ticks: int = 0
    out_of_contact_ticks: int = 0
    conflicting_awards: int = 0
    duplicate_inspections: int = 0
    wasted_flight_distance: float = 0.0
    report_delays: list[int] = field(default_factory=list)

    # Separation (ADR 0014 §1), measured with reservations on or off.
    airborne_ticks: int = 0
    separation_events: int = 0  # at the configured threshold
    separation_events_tight: int = 0  # at half of it
    separation_events_loose: int = 0  # at twice it
    separation_pair_ticks: int = 0
    separation_where: dict[str, int] = field(
        default_factory=lambda: {"base_zone": 0, "asset": 0, "en_route": 0}
    )
    separation_invisible: int = 0  # the pair was in different comms components
    vertex_conflicts: int = 0  # same cell at end of tick, in pair-ticks
    swap_conflicts: int = 0
    # Reservations (ADR 0014). All zero while they are off.
    reservation_failures: int = 0  # no reserved route found: flew the plain one
    reservation_replans: int = 0  # a held route clashed with a claim it could see
    reservation_waits: int = 0  # hover ticks planned into routes
    reservation_detour: float = 0.0  # reserved minus plain route length, summed
    reservation_entries: int = 0  # table size summed over ticks (heartbeat payload)
    # 2.5D (ADR 0016). All stay 0 in a flat world.
    climb_ticks: float = 0.0  # fleet time spent climbing, billed at drain_climb
    cruise_distance: float = 0.0  # level flight on cruise layers
    against_rule_distance: float = 0.0  # the part flown against the layer's direction
    separation_vertical: int = 0  # events with the pair at different heights
