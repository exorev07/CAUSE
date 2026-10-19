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
    state: str
    battery: float
    trust: float
    # MaintenanceState: "ok" | "alerted" | "in_service" (ADR 0012).
    maintenance: str = "ok"
    speed: float
    heading: float
    task_id: str | None = None
    bundle: list[str] = Field(default_factory=list)
    # The client caches paths by path_rev; `path` is omitted when unchanged,
    # which removes the largest recurring payload item.
    path_rev: int = 0
    path: list[LatLon] | None = None
    eta_ticks: int | None = None
    flight_time_s: float = 0.0
    tasks_completed: int = 0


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


class EventFrame(BaseModel):
    tick: int
    kind: str
    text: str
    severity: str


class StateFrame(BaseModel):
    type: Literal["state"] = "state"
    tick: int
    sim_time_s: float
    paused: bool
    drones: list[DroneFrame]
    assets: list[AssetFrame]
    tasks: list[TaskFrame]
    no_fly_zones: list[NoFlyZoneFrame]
    # Present only on ticks where an auction actually cleared.
    awards: list[AwardFrame] = Field(default_factory=list)
    metrics: MetricsFrame
    events: list[EventFrame] = Field(default_factory=list)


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
    blocked_layers: list[int] = Field(default_factory=lambda: [0])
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
        "reset",
    ]
    payload: dict = Field(default_factory=dict)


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
    "reset": ResetPayload,
}
