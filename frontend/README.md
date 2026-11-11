# CAUSE dashboard

The manager-facing view of a running simulation: React 19 + Vite + react-leaflet,
fed by the backend over `/ws`. Run it from the repo root's instructions
(`README.md`); on its own:

```bash
npm install
npm run dev                      # :5173, expects the backend on :8000
npx tsc --noEmit && npm run build
```

`src/types.ts` mirrors `backend/cause/schema.py`; the two change together.

## Layout

| Area | Component | What it holds |
|---|---|---|
| Top bar | `ControlBar` | connection, pause / step / speed, reset, save run and replay |
| Metrics strip | `MetricsStrip` | the same headline numbers the experiment harness writes to CSV |
| Map | `SimMap` | drones, assets, zones, trails, plans, reservations |
| Map, top left | `MapToolbar` | manager actions: flag region, no-fly zone, stress, regional shock, preempt switch |
| Map, top right | `ViewToggles`, zoom, Fit grid | layer visibility |
| Map, bottom left | `ShockPanel` | anomaly recovery chart and table, next to the shock that feeds it |
| Map, bottom right | `MapLegend` | what the drone and asset colours mean |
| Sidebar | `FleetPanel` | one line per drone; the selected drone's detail and bid breakdown |
| Sidebar | `TaskPanel` | Tasks and Events tabs |

## Design rules

- **The chrome is monochrome; colour only means data.** Drone state, asset
  uncertainty, battery and severity each own a palette, all in `src/lib/colors.ts`.
  Buttons, tabs and selected controls use greys and white-on-dark, never a hue (the
  old cyan accent was the `moving` state colour). A new marker must not reuse a data
  colour: orange separation markers once read as assets.
- **Selection is yellow** (`SELECTION_COLOR`), the same on the map ring and the
  fleet row.
- **Shape separates drones from assets**, since their palettes share hues; the
  legend draws drones as quads for that reason.
- **Every panel folds.** The top bar hides the metrics strip and the sidebar; the
  fleet and tasks panels, the map toolbar, the legend and the recovery card fold to
  their headers. Choices persist per browser (`lib/motion.ts`, keys `cause.ui.*`).
  `Collapse` animates unknown heights with a `0fr -> 1fr` grid row.
- **Motion is one system and always optional.** One easing and two durations
  (`--ease`, `--fast`, `--slow`); `prefers-reduced-motion` turns all of it off.

## Drone motion

Drones glide between frames: a linear CSS transition on the marker's transform,
lasting one frame interval. The interval is measured from frame arrivals (App sets
`--frame-ms` on the map), because it depends on the server's tick rate and speed
multiplier. Leaflet moves markers through the same transform when zooming, so
`MotionGuard` in `SimMap` suspends the glide for a snapped zoom; an animated zoom
uses Leaflet's own curve. If drones ever slide across the map on zoom, look there.
`SizeWatcher` re-measures the map when its container changes size (Leaflet only
watches the window), which is what lets the sidebar slide.

## Client-side state worth knowing

- A state frame carries only that tick's awards. `useSimSocket` keeps each drone's
  latest award (`lastAwards`), and the fleet panel shows it while the drone is still
  on that task. A fresh `init` (world rebuilt) clears it and every other cache.
- A drone's `path` is omitted when `path_rev` is unchanged; the client reassembles
  it from its own cache. It is the whole route: draw `path.slice(path_index)`, or
  the drone is joined to its old start by a line through no-fly zones.
- Vite moves to 5174 if 5173 is busy. The backend's CORS allows any local port, so
  save/replay (REST) keep working; the socket never needed CORS.
- Acks and state frames interleave on the socket: route by `type`, never by order.
- The map draws on canvas (`preferCanvas`), so circles, lines and rectangles are not
  DOM nodes; check them by screenshot.
