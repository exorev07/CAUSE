# WebSocket message schema

Resolves the "WebSocket message schema" open item in `Initial-Plan.md`.

**Authority:** `backend/cause/schema.py` (Pydantic).
**Mirror:** `frontend/src/types.ts`.
These two change together; bump `SCHEMA_VERSION` on any breaking change.

Design rationale is in `docs/decisions/0002-fastapi-websocket-full-frame.md`.

---

## Shape

One envelope in each direction, discriminated on `type`:

- Server → client: `init` (once per connection), `state` (per broadcast tick), `ack`
- Client → server: `cmd`

**Acks and state frames interleave.** A state broadcast can land between a command
and its ack, so clients must route on `type` and never assume arrival order. This
is the single most likely thing to get wrong when writing a new client.

**Coordinates.** Everything on the wire is `[lat, lon]`. The backend owns the
cell↔lat/lon transform; the client never converts. Two exceptions are sent as grid
`[x, y]` cells because they are bulk cell sets: `init.obstacles` and
`drones[].reserved_cells`. The client draws them with `origin` and `cell_size_deg`
from `init`, cell edges only, never a position.

---

## `init` — once, on connect

Carries the static payload so it is never repeated:

| Field | Notes |
|---|---|
| `schema_version` | Reject the connection if it exceeds what the client knows |
| `sim_id` | Run id, matches the metrics `run_id` |
| `config` | Tick rate, grid dimensions + origin + `cell_size_deg` + `layer_spacing_m` (0 when flat), safety thresholds, `trust_enabled`, `comms_enabled` (range circles are drawn only when on) |
| `obstacles` | `[x, y]` cells, layer 0. ~1500 entries — the biggest payload in the protocol |
| `base_stations` | Position, *direct* comms range in metres (north-south cell size × `range_cells`; relay carries contact further), charging slots |
| `assets` | **Static** metadata: type, position, criticality, close-inspection flag |

Safety thresholds are sent so the dashboard can draw the bid floor on battery bars
rather than hardcoding a number that might drift from the backend.

## `state` — every `broadcast_every` ticks (default: 5 Hz)

Measured at **~8.7 KB**. Contains only what changes:

- `drones` — position, state, battery, trust, `maintenance` (`ok` / `alerted` /
  `in_service`; an alert stands until servicing clears it), `in_contact` (ground
  hears it this tick, directly or by relay; always true with comms off), `layer` and
  continuous `alt` (in layers; between two while climbing), cruise `speed` and
  heading, task, `bundle` (current task first, then the CBBA queue, ADR 0017),
  `path_rev`, `path`, ETA, `reserved_cells` (grid cells it holds a reservation on,
  halo included; empty unless reservations are on, ADR 0014)
- `assets` — **mutable fields only**: `uncertainty`, `info_value`, `last_inspected_tick`
- `tasks` — live tasks only (`open`/`assigned`/`in_progress`); completed ones would grow without bound.
  Statuses also include `done`, `failed` and `cancelled` (manager, `cancel_task`)
- `no_fly_zones` — current zones as lat/lon polygons
- `awards` — present only on ticks where the auction cleared; includes `components` and the runner-up
- `metrics` — the live strip; same numbers the CSV logger writes
- `events` — bounded ring buffer, drained each broadcast
- `commitment` — the commitment policy in force (the preempt toggle reads this back)
- `shocks` — the last 6 `inject_anomalies` shocks: tick, commitment at the time,
  assets answered so far, mean response, and clearance once all are answered
  (definitions as `experiments/recovery.py`)
- `separations` — losses of separation in the last 300 ticks, at most 30: tick and
  position (the midpoint of the closest approach), oldest first

### Path caching

`path` is the only field large enough to matter per tick, so it is sent **only when
`path_rev` changes**. The server keeps a per-client `{drone_id: path_rev}` map; the
client caches the last path it saw and reuses it when `path` is `null`.

`path` is the **whole** route; `path_index` (sent every tick) is the next waypoint, so
`path[path_index:]` is what is left to fly. Draw only that: the cached route still
holds the cells already flown, and drawing them joins the drone to its old start with
a straight line through obstacles and no-fly zones. A cleared route arrives as `[]`,
never `null`, since `null` means "unchanged".

A client that ignores this will show trails flickering in and out.

The state frame also carries `speed`, the live pace multiplier, so a reloaded tab
shows the real one.

## `cmd` — client → server

Every command carries a `cmd_id` and receives an `ack`. Commands are **validated on
arrival** (immediate feedback) but **applied at the next tick boundary**, so a run
stays reproducible from `(seed, command log)`.

| Action | Payload |
|---|---|
| `select_region` | `bounds {sw, ne}`, `priority` 1–5, optional `min_coverage` |
| `add_no_fly_zone` | `polygon` (≥3 points), optional `blocked_layers` (omitted: every layer, ADR 0016), `label` |
| `remove_no_fly_zone` | `id` |
| `set_pause` | `paused` |
| `step` | `ticks` 1–1000 (only meaningful while paused) |
| `set_speed` | `multiplier` 0–20 |
| `inject_stress` | optional `bounds` (omit for the whole map), `priority` |
| `inject_anomalies` | optional `bounds` (omit for the `shock_region` quadrant), `magnitude` 0.1–1.0 (default 0.65) |
| `set_commitment` | `policy`: `none` or `preempt`; applies at the next tick, not the next decision |
| `cancel_task` | `task_id`; the holder drops it and the asset gets no new task for `tasks.cancel_snooze_ticks` (300) unless the manager flags it again. Refused for verification tasks and tasks held out of contact |
| `set_task_priority` | `task_id`, `priority` 1–5; sets a **live** task's priority and injects the same uncertainty a region flag would |
| `reset` | optional `seed`; rebuilds the world and re-sends `init` to every client; keeps the server preset and the commitment policy |

`select_region` and `inject_stress` are the **same mechanism**: both raise asset
uncertainty via `inject_information()` and let ordinary task generation respond next
tick. There is no special-case manager path — which is the unified-information-source
claim from `Initial-Plan.md` made real in code.

`inject_anomalies` is the shock demo. It raises an anomaly alert on every taskable asset
in the region (criticality at least `generation_threshold`; the rest can never be
answered, Finding 27), through the same `anomalies.raise_anomaly()` the seeded spawner uses.
It is not a priority bump, because only an open anomaly makes a task urgent and
urgency is what preemption acts on (ADR 0011). It draws nothing from the RNG, so a
run still replays from (seed, command log).

### Zone id lifecycle

`add_no_fly_zone` returns an id immediately, but the zone only enters the grid at the
next tick. The id is therefore **reserved at queue time** so a `remove_no_fly_zone`
issued in between still resolves. Ids come from a monotonic counter, not
`len(no_fly_zones)`, so two zones queued in one tick cannot collide.

## `ack`

```json
{"type":"ack","cmd_id":"c-18","ok":true,"result":{"cells":324},"error":null}
{"type":"ack","cmd_id":"c-19","ok":false,"result":null,
 "error":{"code":"invalid_payload","message":"polygon: List should have at least 3 items"}}
```

Error codes: `invalid_command`, `invalid_payload`, `unknown_action`, `not_found`,
`empty_region`, `empty_polygon`, `replaying`, and for task edits `not_live`,
`verification_task`, `holder_out_of_contact`. `message` is shown to the manager
as-is, so it is written as a sentence. A rejected command never terminates
the session.

## Record / replay — HTTP

The simulation is deterministic given its world (seed, preset, bid policy, starting
commitment policy) and the commands it receives, so a run is saved as exactly that:

```json
{"format":"cause-recording","version":1,"seed":42,"preset":"demo","policy":"fixed",
 "commitment":"none","end_tick":1156,
 "commands":[{"tick":303,"action":"inject_anomalies","payload":{}},
             {"tick":507,"action":"set_commitment","payload":{"policy":"preempt"}}]}
```

- `GET /api/recording` returns the run so far. `end_tick` is the current tick.
- `POST /api/replay` with that body rebuilds its world on every connected client
  (each gets a fresh `init`) and re-issues each command at its `tick`. A bad preset,
  policy or non-world action is a 400; a malformed body is a 422.

Only **world** commands are recorded (`select_region`, `add_no_fly_zone`,
`remove_no_fly_zone`, `inject_stress`, `inject_anomalies`, `set_commitment`,
`cancel_task`, `set_task_priority`).
Pause, speed and step change when ticks happen, never what happens in them. `tick`
is the tick the command was issued at, and it applies at the next tick boundary,
the same as live. While a replay plays, world commands are refused with
`replaying`, and `state.replay` carries `end_tick` and how many commands have been
applied. Once the last command has played and `end_tick` is reached, `replay`
becomes null and the run carries on live. Commands replayed are recorded again, so
saving after a replay gives the same run back. `reset` ends a replay and starts a
new recording. `state.recorded_commands` counts the current recording.
