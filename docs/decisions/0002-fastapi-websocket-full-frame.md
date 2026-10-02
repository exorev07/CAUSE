# 0002 — FastAPI + WebSocket, full frames with a one-time `init`

**Status:** accepted · **Date:** 2026-10-02

## Context

The dashboard needs live drone positions at a smooth frame rate, plus a way to
send manager commands back. `Initial-Plan.md` left the message schema as an
explicit open item.

Scale: ~10 drones, ~60 assets, ~40 live tasks, 5 Hz to the client.

## Decision

**FastAPI + uvicorn.** The simulation runs in the same process as the server,
advanced by one asyncio task, so there is no IPC and no shared-state locking.
Pydantic models double as the wire contract and its documentation.

**Full state frames, not deltas**, plus one `init` frame per connection carrying
the static payload (obstacle bitmap, asset metadata, base stations, safety
thresholds).

**One exception to "full":** a drone's planned path is sent only when its
`path_rev` changes. Measured frames are ~8.7 KB; paths are the only field large
enough to matter.

## Alternatives rejected

- **Delta frames.** Would cut bandwidth that is not scarce, in exchange for a
  reconciliation bug class: one dropped frame leaves the UI permanently wrong.
  The envelope is discriminated on `type`, so a `delta` variant can be added later
  if profiling ever justifies it.
- **Flask-SocketIO.** An extra protocol layer and a client dependency for no gain.
- **Raw `websockets`.** Would mean hand-rolling the HTTP endpoints alongside it.
- **Django Channels.** Overkill at this scale.

## Consequences

- A dropped frame is self-healing: the next one is authoritative.
- **Acks and state frames interleave on the socket.** The client must route by
  `type`, never by arrival order. The server tests are written this way
  deliberately, as a model for the frontend.
- Commands are validated on arrival (immediate feedback) but applied at the next
  tick boundary, so a run stays reproducible from `(seed, command log)`.
- A no-fly zone id is reserved at queue time, because a zone added and removed
  within the same tick would otherwise fail its existence check. Zone ids come
  from a monotonic counter, not `len(no_fly_zones)`, so two zones queued in one
  tick cannot collide.
