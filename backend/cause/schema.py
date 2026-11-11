"""The WebSocket contract. Pydantic models for every frame and command.

INVARIANT: this file and `frontend/src/types.ts` change together. Bump
SCHEMA_VERSION on any breaking change. `docs/message-schema.md` is the prose
reference.

Design: full frames, not deltas, plus a one-time `init`. At ~10 drones / ~60
assets / ~40 tasks this is ~15-25 KB per frame at 5 Hz, which is fine on
localhost, and deltas would introduce a reconciliation bug class (one dropped
frame => permanently wrong UI) for no real gain. The large static data -- the
obstacle bitmap, asset metadata, base stations -- goes in `init` once.

Positions cross the wire as [lat, lon]. The backend owns the transform so the
frontend never does coordinate maths; see docs/architecture.md invariant 7.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field

SCHEMA_VERSION = 1

LatLon = tuple[float, float]


# -- server -> client: init ------------------------------------------------


class GridInfo(BaseModel):
    width: int
    height: int
    layers: int
    origin: LatLon
    cell_size_deg: float
    # Height between altitude layers, for the altitude readout (ADR 0016). 0 when flat.
    layer_spacing_m: float = 0.0


class ConfigInfo(BaseModel):
    tick_rate_hz: float
    broadcast_every: int
    n_drones: int
    grid: GridInfo
    # Surfaced so the dashboard can draw threshold lines rather than hardcoding.
    min_battery_to_bid: float
    return_to_base_battery: float
    max_wind_speed: float
    # Trust scores only move when cross-checks update them; otherwise every
    # drone sits at 1.0 and a trust bar would be noise, so the client hides it.
    trust_enabled: bool = False
    trust_alert_threshold: float = 0.7
    # Off, every drone hears ground instantly and the base range circles would
    # suggest a limit that does not exist, so the client draws them only when on.
    comms_enabled: bool = False


class BaseStationInfo(BaseModel):
    id: str
    pos: LatLon
    comms_range_m: float
    slots: int


class AssetInfo(BaseModel):
    """Static asset metadata. Mutable fields ride in the per-tick frame."""

    id: str
    type: str
    pos: LatLon
    criticality: float
    requires_close_inspection: bool


class InitFrame(BaseModel):
    type: Literal["init"] = "init"
    schema_version: int = SCHEMA_VERSION
    sim_id: str
    config: ConfigInfo
    # Layer-0 static obstacles as [x, y] grid cells. Sent once -- this is the
    # single largest payload in the protocol.
    obstacles: list[tuple[int, int]]
    base_stations: list[BaseStationInfo]
    assets: list[AssetInfo]


# -- server -> client: state ----------------------------------------------


class DroneFrame(BaseModel):
    id: str
    pos: LatLon
    layer: int
    # Continuous altitude in layers; between two while climbing (ADR 0016).
    alt: float = 0.0
    state: str
    battery: float
    trust: float
    # MaintenanceState: "ok" | "alerted" | "in_service" (ADR 0012).
    maintenance: str = "ok"
    # Whether ground hears this drone this tick, directly or by relay (ADR 0013).
    # Always true with comms off.
    in_contact: bool = True
    speed: float
    heading: float
    task_id: str | None = None
    bundle: list[str] = Field(default_factory=list)
    # The client caches paths by path_rev; `path` is omitted when unchanged,
    # which removes the largest recurring payload item. `path` is the whole
    # route; `path_index` is the next waypoint, so path[path_index:] is what is
    # left to fly. Without it a cached route goes stale as the drone advances.
    path_rev: int = 0
    path: list[LatLon] | None = None
    path_index: int = 0
    eta_ticks: int | None = None
    flight_time_s: float = 0.0
    tasks_completed: int = 0
    # Grid [x, y] cells this drone holds a reservation on, halo included (ADR
    # 0014). Empty unless reservations are on. Cells, not lat/lon, like
    # `obstacles`: ~50 per drone with the halo, every frame.
    reserved_cells: list[tuple[int, int]] = Field(default_factory=list)


class AssetFrame(BaseModel):
    """Mutable asset state only -- static metadata came in `init`, keyed by id."""

    id: str
    uncertainty: float
    info_value: float
    last_inspected_tick: int | None = None


class TaskFrame(BaseModel):
    id: str
    asset_id: str
    pos: LatLon
    status: str
    assigned_drone_id: str | None = None
    info_value: float
    priority: int
    origin: str
    created_tick: int


class NoFlyZoneFrame(BaseModel):
    id: str
    polygon: list[LatLon]
    blocked_layers: list[int]
    label: str = ""


class AwardFrame(BaseModel):
    """One auction result, with the breakdown the explainability panel needs."""

    task_id: str
    drone_id: str
    value: float
    components: dict[str, float]
    runner_up_drone_id: str | None = None
    runner_up_value: float | None = None


class MetricsFrame(BaseModel):
    tasks_open: int
    tasks_assigned: int
    tasks_done: int
    tasks_failed: int
    completion_rate: float
    mean_uncertainty: float
    mean_battery: float
    min_battery: float
    drones_idle: int
    drones_grounded: int
    load_gini: float
    wind_speed: float
    # Unanswered anomaly alerts: what preemption exists to bring down.
    anomalies_open: int = 0


class EventFrame(BaseModel):
    tick: int
    kind: str
    text: str
    severity: str


class SeparationFrame(BaseModel):
    """One recent loss of separation (ADR 0014): where two drones came too close."""

    tick: int
    pos: LatLon


class ShockFrame(BaseModel):
    """One dashboard shock and how far the fleet has got answering it.

    Same definitions as `experiments/recovery.py`: an asset is answered at its
    first inspection after the shock; `clearance` is until the last one.
    """

    tick: int
    commitment: str
    assets: int
    answered: int
    mean_response_ticks: float | None = None  # over the answered assets so far
    clearance_ticks: int | None = None  # set once every asset is answered


class ReplayFrame(BaseModel):
    """Present while a loaded recording is still being played back."""

    end_tick: int
    commands_total: int
    commands_applied: int


class StateFrame(BaseModel):
    type: Literal["state"] = "state"
    tick: int
    sim_time_s: float
    paused: bool
    # The live pace multiplier. Sent so a reloaded or second tab shows the real
    # one instead of assuming 1x.
    speed: float = 1.0
    drones: list[DroneFrame]
    assets: list[AssetFrame]
    tasks: list[TaskFrame]
    no_fly_zones: list[NoFlyZoneFrame]
    # Present only on ticks where an auction actually cleared.
    awards: list[AwardFrame] = Field(default_factory=list)
    metrics: MetricsFrame
    events: list[EventFrame] = Field(default_factory=list)
    # The commitment policy in force, so the toggle shows the server's truth.
    commitment: str = "none"
    shocks: list[ShockFrame] = Field(default_factory=list)
    # Separation events from the last SEPARATION_SHOWN_TICKS ticks, oldest first.
    separations: list[SeparationFrame] = Field(default_factory=list)
    # World commands recorded so far in this run (what "save run" would hold).
    recorded_commands: int = 0
    replay: ReplayFrame | None = None


# -- client -> server: commands -------------------------------------------


class Bounds(BaseModel):
    sw: LatLon
    ne: LatLon


class SelectRegionPayload(BaseModel):
    bounds: Bounds
    priority: int = Field(default=3, ge=1, le=5)
    min_coverage: int | None = None


class AddNoFlyZonePayload(BaseModel):
    polygon: list[LatLon] = Field(min_length=3)
    # None blocks every layer: a no-fly zone is a volume, and one on L0 alone
    # would let cruise traffic fly straight over it (ADR 0016 §6).
    blocked_layers: list[int] | None = None
    label: str = ""


class RemoveNoFlyZonePayload(BaseModel):
    id: str


class SetPausePayload(BaseModel):
    paused: bool


class StepPayload(BaseModel):
    ticks: int = Field(default=1, ge=1, le=1000)


class SetSpeedPayload(BaseModel):
    multiplier: float = Field(default=1.0, gt=0.0, le=20.0)


class InjectStressPayload(BaseModel):
    """A burst of urgent work. Same mechanism as select_region, larger magnitude."""

    bounds: Bounds | None = None  # None = the whole map
    priority: int = Field(default=5, ge=1, le=5)


class InjectAnomaliesPayload(BaseModel):
    """A regional shock: an anomaly alert on every taskable asset in the region.

    Anomalies, not a priority bump, because only an open anomaly makes a task
    urgent, and urgency is what preemption acts on (ADR 0011). Fixed magnitude
    (the middle of the seeded range) so a run replays from its command log.
    """

    # None = the quadrant the `shock_region` experiments hit (x, y < half the grid).
    bounds: Bounds | None = None
    magnitude: float = Field(default=0.65, ge=0.1, le=1.0)


class SetCommitmentPayload(BaseModel):
    policy: Literal["none", "preempt"]


class CancelTaskPayload(BaseModel):
    task_id: str


class SetTaskPriorityPayload(BaseModel):
    task_id: str
    priority: int = Field(ge=1, le=5)


class ResetPayload(BaseModel):
    seed: int | None = None


class Command(BaseModel):
    """One manager action. Queued and applied at a tick boundary, never mid-tick."""

    type: Literal["cmd"] = "cmd"
    cmd_id: str
    action: Literal[
        "select_region",
        "add_no_fly_zone",
        "remove_no_fly_zone",
        "set_pause",
        "step",
        "set_speed",
        "inject_stress",
        "inject_anomalies",
        "set_commitment",
        "cancel_task",
        "set_task_priority",
        "reset",
    ]
    payload: dict = Field(default_factory=dict)


# -- recordings -------------------------------------------------------------


class RecordedCommand(BaseModel):
    """A world command and the tick it was issued at (applied at tick + 1)."""

    tick: int = Field(ge=0)
    action: str
    payload: dict = Field(default_factory=dict)


class Recording(BaseModel):
    """A run as (world, command log). The sim is deterministic given both, so
    this is the whole run: replay re-simulates it rather than storing frames."""

    format: Literal["cause-recording"] = "cause-recording"
    version: Literal[1] = 1
    seed: int
    preset: str
    policy: str
    commitment: str  # the commitment policy at tick 0; later toggles are commands
    end_tick: int = Field(ge=0)
    commands: list[RecordedCommand] = Field(default_factory=list)


# -- server -> client: ack ------------------------------------------------


class AckError(BaseModel):
    code: str
    message: str


class Ack(BaseModel):
    type: Literal["ack"] = "ack"
    cmd_id: str
    ok: bool
    result: dict | None = None
    error: AckError | None = None


ServerFrame = Annotated[InitFrame | StateFrame | Ack, Field(discriminator="type")]

PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    "select_region": SelectRegionPayload,
    "add_no_fly_zone": AddNoFlyZonePayload,
    "remove_no_fly_zone": RemoveNoFlyZonePayload,
    "set_pause": SetPausePayload,
    "step": StepPayload,
    "set_speed": SetSpeedPayload,
    "inject_stress": InjectStressPayload,
    "inject_anomalies": InjectAnomaliesPayload,
    "set_commitment": SetCommitmentPayload,
    "cancel_task": CancelTaskPayload,
    "set_task_priority": SetTaskPriorityPayload,
    "reset": ResetPayload,
}
