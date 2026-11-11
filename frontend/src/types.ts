/**
 * Mirror of backend/cause/schema.py.
 *
 * INVARIANT: this file and schema.py change together. If the backend bumps
 * SCHEMA_VERSION, update SCHEMA_VERSION here and reconcile the shapes.
 */

export const SCHEMA_VERSION = 1;

/** [latitude, longitude] — the backend owns the transform; never convert here. */
export type LatLon = [number, number];

export type DroneStateName =
  | 'idle'
  | 'moving'
  | 'inspecting'
  | 'returning'
  | 'charging'
  | 'grounded';

/** An alert stands until servicing clears it (ADR 0012). */
export type MaintenanceStateName = 'ok' | 'alerted' | 'in_service';

export type TaskStatusName =
  | 'open' | 'assigned' | 'in_progress' | 'done' | 'failed' | 'cancelled';

export type Severity = 'info' | 'warning' | 'critical';

// -- init ------------------------------------------------------------------

export interface GridInfo {
  width: number;
  height: number;
  layers: number;
  origin: LatLon;
  cell_size_deg: number;
  /** Height between altitude layers (ADR 0016); 0 in a flat world. */
  layer_spacing_m: number;
}

export interface ConfigInfo {
  tick_rate_hz: number;
  broadcast_every: number;
  n_drones: number;
  grid: GridInfo;
  min_battery_to_bid: number;
  return_to_base_battery: number;
  max_wind_speed: number;
  /** Off: every trust score stays at 1.0, so the trust bar is hidden. */
  trust_enabled: boolean;
  trust_alert_threshold: number;
  /** Off: every drone hears ground, so the base range circles are not drawn. */
  comms_enabled: boolean;
}

export interface BaseStationInfo {
  id: string;
  pos: LatLon;
  /** Direct range only; drones relay contact beyond it (ADR 0013). */
  comms_range_m: number;
  slots: number;
}

/** Static asset metadata. Mutable fields arrive per tick in AssetFrame. */
export interface AssetInfo {
  id: string;
  type: string;
  pos: LatLon;
  criticality: number;
  requires_close_inspection: boolean;
}

export interface InitFrame {
  type: 'init';
  schema_version: number;
  sim_id: string;
  config: ConfigInfo;
  /** [x, y] grid cells, layer 0. The largest payload in the protocol. */
  obstacles: [number, number][];
  base_stations: BaseStationInfo[];
  assets: AssetInfo[];
}

// -- state -----------------------------------------------------------------

export interface DroneFrame {
  id: string;
  pos: LatLon;
  layer: number;
  /** Continuous altitude in layers; between two while climbing. */
  alt: number;
  state: DroneStateName;
  battery: number;
  trust: number;
  maintenance: MaintenanceStateName;
  /** Ground hears this drone this tick, directly or by relay. Always true with comms off. */
  in_contact: boolean;
  speed: number;
  heading: number;
  task_id: string | null;
  bundle: string[];
  /** Cache key for `path`: null path + unchanged rev means "reuse what you have". */
  path_rev: number;
  /** The whole route, sent only when `path_rev` changes; [] once cleared. */
  path: LatLon[] | null;
  /** Next waypoint: `path.slice(path_index)` is what is left to fly. Every tick. */
  path_index: number;
  eta_ticks: number | null;
  flight_time_s: number;
  tasks_completed: number;
  /** Grid [x, y] cells it holds a reservation on, halo included (ADR 0014).
   *  Empty unless reservations are on. Cells, like `obstacles`. */
  reserved_cells: [number, number][];
}

export interface AssetFrame {
  id: string;
  uncertainty: number;
  info_value: number;
  last_inspected_tick: number | null;
}

export interface TaskFrame {
  id: string;
  asset_id: string;
  pos: LatLon;
  status: TaskStatusName;
  assigned_drone_id: string | null;
  info_value: number;
  priority: number;
  origin: string;
  created_tick: number;
}

export interface NoFlyZoneFrame {
  id: string;
  polygon: LatLon[];
  blocked_layers: number[];
  label: string;
}

/** An auction result. `components` drives the bid-explainability panel. */
export interface AwardFrame {
  task_id: string;
  drone_id: string;
  value: number;
  components: Record<string, number>;
  runner_up_drone_id: string | null;
  runner_up_value: number | null;
}

export interface MetricsFrame {
  tasks_open: number;
  tasks_assigned: number;
  tasks_done: number;
  tasks_failed: number;
  completion_rate: number;
  mean_uncertainty: number;
  mean_battery: number;
  min_battery: number;
  drones_idle: number;
  drones_grounded: number;
  load_gini: number;
  wind_speed: number;
  /** Unanswered anomaly alerts: what preemption exists to bring down. */
  anomalies_open: number;
}

/** A dashboard shock and its recovery so far (definitions as experiments/recovery.py). */
/** One recent loss of separation (ADR 0014): where two drones came too close. */
export interface SeparationFrame {
  tick: number;
  pos: LatLon;
}

export interface ShockFrame {
  tick: number;
  commitment: CommitmentName;
  assets: number;
  answered: number;
  mean_response_ticks: number | null;
  /** Null until every shocked asset has been inspected. */
  clearance_ticks: number | null;
}

/** What the preempt toggle can set. The server may run others in experiments. */
export type CommitmentName = 'none' | 'preempt';

export interface EventFrame {
  tick: number;
  kind: string;
  text: string;
  severity: Severity;
}

export interface StateFrame {
  type: 'state';
  tick: number;
  sim_time_s: number;
  paused: boolean;
  /** Live pace multiplier (wall clock only; never changes a result). */
  speed: number;
  drones: DroneFrame[];
  assets: AssetFrame[];
  tasks: TaskFrame[];
  no_fly_zones: NoFlyZoneFrame[];
  awards: AwardFrame[];
  metrics: MetricsFrame;
  events: EventFrame[];
  commitment: string;
  shocks: ShockFrame[];
  /** Separation events from the last few hundred ticks, oldest first. */
  separations: SeparationFrame[];
  /** World commands recorded so far: what "save run" would hold. */
  recorded_commands: number;
  /** Present while a loaded recording is still playing back. */
  replay: ReplayFrame | null;
}

export interface ReplayFrame {
  end_tick: number;
  commands_total: number;
  commands_applied: number;
}

// -- recordings ------------------------------------------------------------

/** A world command and the tick it was issued at. */
export interface RecordedCommand {
  tick: number;
  action: CommandAction;
  payload: Record<string, unknown>;
}

/** A run as (world, command log); replay re-simulates it. Mirrors schema.Recording. */
export interface Recording {
  format: 'cause-recording';
  version: 1;
  seed: number;
  preset: string;
  policy: string;
  commitment: string;
  end_tick: number;
  commands: RecordedCommand[];
}

// -- commands --------------------------------------------------------------

export interface Bounds {
  sw: LatLon;
  ne: LatLon;
}

export type CommandAction =
  | 'select_region'
  | 'add_no_fly_zone'
  | 'remove_no_fly_zone'
  | 'set_pause'
  | 'step'
  | 'set_speed'
  | 'inject_stress'
  | 'inject_anomalies'
  | 'set_commitment'
  | 'cancel_task'
  | 'set_task_priority'
  | 'reset';

export interface Command {
  type: 'cmd';
  cmd_id: string;
  action: CommandAction;
  payload: Record<string, unknown>;
}

export interface Ack {
  type: 'ack';
  cmd_id: string;
  ok: boolean;
  result: Record<string, unknown> | null;
  error: { code: string; message: string } | null;
}

/**
 * Anything the server can send. Acks and state frames interleave, so always
 * discriminate on `type` — never assume arrival order.
 */
export type ServerMessage = InitFrame | StateFrame | Ack;
