# 0016 — 2.5D altitude: inspect low, cruise high, layer by heading

**Status:** proposed 2026-10-19; open decisions delegated by Ekansh the same day (see "Decisions and why"); gate passed 2026-10-19 (Finding 37: A ≈ 85–89% at L\* = 16, so `low_factor` = 2.0; climbing costs up to ~37% more energy) · built 2026-10-20 (`low_factor` 3.0 / `heading_factor` 1.0, see Implementation notes); 261 tests pass and the flat world reproduces Finding 32 bit-identically (8 runs, `data/runs/scratch_altitude/repro.py`); campaign 2026-10-20 (Finding 38): H1b passes (72-73% cut), H2 fails (latency +21-27%, `anomaly` completion -1.5 pts), H3 fails; the halo control arm cuts 98% at no cost, so altitude stays off by default · **Date:** 2026-10-19 · **Implements:** roadmap buffer item 12 (`Initial-Plan.md` §Path planning: "altitude added as a discrete 2.5D layer", "altitude flexibility narrows to ~0 during final close-inspection approach", "no separate climb vs. detour logic")

## Context

The seam is real but shallow. `Cell` is `(x, y, layer)`, the grid keeps
per-layer obstacle and no-fly masks, `NoFlyZone.blocked_layers` exists, and
`Grid.neighbors()` adds vertical edges once `layers > 1`. Everything *after* the
graph is still flat:

1. **A vertical move is free in time and energy.** `drone.advance` and
   `planner.route_slots` time a leg by `hypot(dx, dy)`, so a climb takes zero
   ticks, and `drain_climb` (0.030) is never read. The only cost of a climb is
   the hardcoded 2.5 inside A* (`grid.py`, `octile_distance`).
2. **`path.cost` is treated as cells of flight.** `SafetyLayer.sortie_energy`
   divides it by `speed`. Any cost in A* that is not distance (a climb priced
   above its distance, a preference for one layer) would distort the sortie
   floor. This is where this layer's operational defect would come from
   (Findings 12, 19, 29 pattern), so it gets fixed first.
3. **Separation is 2D.** `separation.closest_approach` ignores layer. A second
   layer would separate nobody in the metric.
4. **`requires_close_inspection`** is drawn for ~30% of assets and read by
   nothing except the bid feature vector.
5. Obstacles are scattered on layer 0 only. Manager no-fly zones default to
   `blocked_layers=[0]`.

**What 2.5D is for here.** It is not a novelty claim (ADR 0005). The roadmap
justifies it with Finding 32's residue: reservations remove every same-cell
conflict, but separation events fall only 21–23%. The residue at 20 seeds
(`data/runs/reservations/analysis/hypotheses.txt`, `anomaly`, reservations on):

| | asset (≤ 1 cell) | en route | base zone |
|---|---|---|---|
| `nearest` | 165 (75%) | 50 | 4 |
| `urgency+preempt` | 149 (72%) | 56 | 3 |

So **three quarters of the residue is at assets**, where a drone inspects
low. A layer scheme that only separates en-route crossings could reach at most
~25% of it. Altitude helps the asset share only if traffic passing an asset is
*above* the drone inspecting it.

**Why plain edge costs are not enough.** The plan says altitude is "just
another edge type" and A* picks climb, wait or detour by cost. With a
same-cell table that predicts no gain: Finding 32 shows a clash is resolved by
choosing another equally short sideways route, at zero cost. A climb is never
cheaper than that, so drones would stay on layer 0 and the residue (drones one
cell apart, which the table does not see) would be untouched. Altitude only
separates traffic if the fleet is *structured* by layer.

## Decision

Keep the plan's principle (no if/else rule, A* chooses), and get the
structure by **pricing it into the edges**.

### 1. Layers

`grid.layers = 3`, `layer_spacing_m = 30`:

| Layer | Height AGL | Use |
|---|---|---|
| L0 | 30 m | takeoff, landing, inspection, short hops |
| L1 | 60 m | cruise, eastbound |
| L2 | 90 m | cruise, westbound |

90 m keeps the fleet under the common 120 m small-UAS ceiling, which the paper
cites as the reason for three layers and not more. At 20 m per cell the spacing
is 1.5 cells.

### 2. Physics: vertical edges cost time and energy

- Vertical speed `climb_speed = speed / 3` (multirotors climb at roughly a third
  of cruise speed). One layer is 1.5 cells, which takes 2.25 ticks.
- Drain: `drain_climb` going up, `drain_move` going down and in level flight.
- **One timing function** (`Grid.edge_flight(a, b)`) is used by `advance`,
  `route_slots` and the timed search, so the motion, the reservations and the
  search cannot disagree (the ADR 0014 "a slot is the motion of one tick" rule,
  extended).
- `Drone.pos` gains a continuous altitude: `alt: float` in layers, beside the
  discrete `layer`. Climbing drones are between layers, and the metric needs
  that.

### 3. Path cost is split: physical vs preference

`Path` carries two numbers:

- **`cost`**: what A* minimised, preferences included.
- **`energy_cells`**: horizontal distance plus each vertical edge's energy,
  expressed in cells of level flight (climb one layer = `drain_climb × 2.25 /
  (drain_move / speed)` ≈ 11 cells, descend ≈ 4.5 cells at today's drains).

`sortie_energy`, `BidContext.path_cost` and every bid read `energy_cells`. Bids
and the floor stay physical, and preference terms never reach the safety layer
(invariant 4) or a policy comparison. At `layers = 1` the two are equal, so
every existing number reproduces.

The hardcoded 2.5 goes. Vertical edge costs and the heuristic's per-layer term
come from config, and the heuristic uses the cheaper of up and down, so it
stays admissible.

### 4. Structure as edge costs (no rules)

Two preference terms on horizontal edges, both in `AltitudeConfig`:

- **Low-flight penalty** `low_factor` (default **3.0**; see Implementation
  notes for why not the gate's 2.0): a horizontal cell on L0 costs 3×. Climbing
  to L1 and back costs ~16 cells and to L2 ~32, so A* climbs eastbound legs
  longer than ~8 cells and westbound legs longer than ~16, and short hops
  (adjacent assets on one line) stay low. That gives "inspect low, cruise high"
  without a rule, and a break-even leg length the gate can check against the
  real leg distribution.
- **Wrong-direction penalty** `heading_factor` (default **1.0**): on L1 an edge
  with `dx < 0` costs (1 + 1.0)× per cell, and on L2 an edge with `dx > 0` does.
  This is the semicircular rule of manned aviation, as a cost. Edges with
  `dx = 0` are free on both cruise layers. A leg can break the rule when obeying
  it costs more, which is reported (`against_rule_share`).

The timed search (ADR 0014) gets the vertical edges through `Grid.neighbors()`
like any other, so with reservations on, *climb* joins *wait* and *detour* as a
way to resolve a clash, chosen by cost. That is the plan's
climb/wait/detour comparison, with no second decision system.

### 5. Close inspection: a level final approach

For a task with `requires_close_inspection`, vertical edges are removed within
`approach_cells` (default 3) of the asset, in that search only: the drone must
reach L0 before the last three cells and fly in level. "Altitude flexibility
narrows to ~0" from the plan, and the first real use of the flag. Other tasks
may descend straight down onto the asset column. Every inspection is flown at
L0.

### 6. Obstacles and no-fly zones

- **Scattered obstacles span all layers by default.** The horizontal geometry is
  then identical with altitude on and off, so a campaign difference comes from
  separation, not from routes that now fly over buildings.
  `altitude.low_obstacle_fraction` (default 0) makes some obstacles L0-only,
  for the demo's climb-over.
- **A no-fly zone blocks all layers by default** (`blocked_layers=None` means
  all). A real NFZ is a volume. Today's default `[0]` would let cruise traffic
  fly straight over it. A manager can still pick layers. At `layers = 1` this is
  the same thing.

### 7. Separation in 3D

`closest_approach` works in 3D, with `z = alt × spacing_cells`. Two drones in
level flight on adjacent layers are 1.5 cells apart, so they are separated at
the 1-cell threshold and the 0.5 sensitivity level, but **not** at 2 cells. The
loose count will show little or no altitude effect, by construction, and the
paper says so. The vertex/swap counts use full `(x, y, layer)` cells. New split:
events with `|dz| > 0` (mid-climb encounters).

### 8. Gate before the build

Measure the ceiling first (the ADR 0009/0010 lesson). A scratch run, with your
go-ahead, 8 workers: the current code, reservations **on**, `anomaly`, both
Finding 32 policies, 5 seeds (10 runs × 4000 ticks). A hook on
`SeparationTracker` logs each 1-cell event: both drones' states, distance to
each one's leg origin and destination, and headings. Also logged: the leg-length
distribution, and legs per run.

Each event is classified by what the structure would do if every drone followed
it. A drone is *low* if it is inspecting, on a pad, or within the
climb/approach distance of its leg's ends, or if its leg is below the
break-even length. Otherwise it is *cruising*, on the layer its heading picks.

- **addressable**: one low and one cruising, or both cruising on different
  layers;
- **not addressable**: both low (two drones working neighbouring assets, or one
  arriving where another inspects), or both cruising in the same semicircle.

`A` = the addressable share of the residue. Proposed rule:

- **A ≥ 40%**: build, then run the campaign (§9).
- **15% ≤ A < 40%**: build. The campaign shrinks to the cost check (H2), with
  the cut reported, not tested. The finding is that the residue is mostly
  co-located low traffic.
- **A < 15%**: record the finding ("altitude cannot reach Finding 32's
  residue"). Building it for the demo only is your call.

The gate also prices H2: legs per run × the climb overhead per leg gives the
expected latency and energy cost before anything is built, and the latency
threshold is set from it.

`A` is reported as a function of the break-even length L\* (0 to 48 cells),
because `low_factor` sets L\* and the right value depends on the leg
distribution. The ADR 0014 gate already puts the median route at 10 drones in
`anomaly` at ~14 ticks (~28 cells), *below* the 32-cell break-even of
`low_factor = 1.5`. At that default most legs would stay low. The gate picks
`low_factor` as the largest L\* whose addressable share is within 5 points of
the L\* = 0 maximum, so climbs are bought only where they separate something.
The rule above is applied at that L\*.

**Outcome (2026-10-19, Finding 37).** The run reproduced Finding 32's
per-run counts exactly. `A` = 85% (`nearest`) and 89% (`urgency+preempt`) at
L\* = 16, flat below that and falling above (67–70% at 24). So L\* = 16,
`low_factor` = 2.0, and the full campaign runs. The asset residue is
*inspecting + moving*, which "inspect low, cruise high" separates. The cost is
the risk: up to ~37% more energy (an upper bound, since air replans are
counted as climbs) and ~6.75 extra ticks per climbing leg.

### 9. Experiment and pre-registered hypotheses (if the gate passes)

20 seeds, 4000 ticks, 10 drones, trust off, `nearest` and `urgency+preempt`.

| Arm | anomaly | nominal | energy_scarce |
|---|---|---|---|
| reservations (Finding 32's `_res`, reused if they re-run bit-identically) | ✓ | ✓ | new |
| reservations + **halo** (claim the 8 neighbours too, 2D) | ✓ | ✓ | |
| reservations + altitude | ✓ | ✓ | ✓ |
| altitude only | ✓ | | |
| reservations + altitude, comms R = 40 / dropout 0.2 | ✓ | | |
| reservations + altitude, **one cruise layer** (`layers = 2`, no heading term) | ✓ | | ✓ |

About 400 new runs. The one-cruise-layer arm was added after the gate: the
heading split makes westbound legs climb two layers, and Finding 37 bounds
what it buys at 22–37 points of `A`. If one layer gets most of the cut for
two thirds of the climb cost, that is the design to recommend. **The halo arm is the control a reviewer will ask for**:
the residue is drones one cell apart, and a table that also claims neighbours
attacks it in 2D at the price of more detours. If halo matches altitude at a
lower cost, that is the finding, and the paper reports it.

Pre-registered after the gate and before the campaign (proposals):

- **H1a, structure works (correctness):** events between two drones in level
  flight on different layers for the whole tick = **0** at 1 cell. A miss is a
  bug.
- **H1b, it matters (headline):** reservations + altitude cut 1-cell events vs
  reservations alone by **≥ 0.6 × A = 50%** (A = 85%, the lower of the two
  policies), p < 0.05 (paired Wilcoxon). The bar is tied to the measured
  ceiling, not to a hoped-for number.
- **H2, cost:** completion within **1 point**, groundings **not up** (on
  `energy_scarce` too), mean latency up **≤ 8%**. The gate predicts ~6%: ~78%
  of legs climb, at +6.75 ticks each, against a ~90-tick mean latency. 8% is
  that plus 2 points. Energy is reported, not tested; the gate's upper bound is
  +37%.
- **H3, comms-independent:** at R = 40 / dropout 0.2 the altitude cut is
  **≥ 75%** of its comms-off size. The structure needs no messages, unlike the
  table (Finding 30/32), so this should pass easily, and a failure would mean
  the residue was mostly the timed search's doing.
- **Reported:** halo vs altitude (cut, detour, waits, energy), `against_rule_share`,
  climbs per leg, the 0.5/2-cell levels, the `|dz| > 0` split, climb-over counts.

## Alternatives rejected

- **Pure edge costs, no preference terms.** This is the plan's literal reading.
  As argued in Context, it predicts drones stay on L0 and nothing changes.
  §4 keeps its mechanism (A* by cost) and adds the structure as costs.
- **Hard layer rules** ("eastbound must fly L1"). Brittle at short hops and
  around NFZs, and the plan explicitly rejects if/else altitude logic.
- **Continuous altitude.** Explodes the search, and the plan says discrete.
- **Layer assignment by drone id or by auction.** Id bands separate drones from
  each other permanently, but not from inspectors below. Auctioning layers
  adds a second negotiation for no gain over a heading rule needing no
  messages.
- **Obstacles L0-only by default.** That is more realistic, but routes would
  shorten when altitude is on, and the campaign would mix a routing gain into
  the separation result. Kept as a demo option instead.

## Consequences

- **Off by default.** `layers = 1` reproduces every campaign bit-identically:
  `alt = layer = 0`, `energy_cells == cost`, 3D separation equals 2D, an
  all-layers NFZ is `[0]`. Tested as in ADR 0014.
- **No randomness** beyond `low_obstacle_fraction`, which draws from
  `state.rng` only when it is above 0 (otherwise the stream would shift and
  break bit-identity).
- **Schema:** `DroneFrame.alt` (float, layers), `NoFlyZone.blocked_layers`
  optional, plus `layer_spacing_m` in `init`. `schema.py` and `types.ts` change
  together.
- **Dashboard (minimal; refinement is yours):** altitude in metres in the
  tooltip and fleet panel, a layer tint on the drone marker, layer checkboxes
  in the NFZ dialog.
- Touches `config.py` (`AltitudeConfig`), `grid.py`, `planner.py`, `drone.py`,
  `bidding/safety.py`, `separation.py`, `sim.py` (path energy at bid sites,
  close-approach constraint), `schema.py`, `commands.py`, and the frontend
  types. About 500 lines with tests, plus the gate script.
- **Expected defect to check first:** climb energy missing from the sortie
  floor (§3). The campaign reports groundings, and any increase is a defect to
  fix, not a result.

## Decisions and why

Ekansh delegated these on 2026-10-19, as with ADR 0014's thresholds.

1. **Structure as edge costs (§4), not plain A*.** The plan's mechanism is
   kept: every choice is A* minimising cost, with no climb/detour branch. Its
   literal reading (distance and climb cost only) has a predictable null
   result (Context), and building a feature known to do nothing would waste
   the item. The paper states the preference terms as part of the method.
2. **Gate at 40% / 15%, H1b at 0.6 × A.** At ~11 residue events per run,
   A = 40% puts ~4.4 addressable events per run, about 88 per arm over 20
   seeds. A 0.6 × A cut (~2.6 per run) is then detectable by a paired test,
   which is ADR 0014's power argument for its 5-event gate. Below 15% (~1.6 per
   run) no cut could be shown however well the layers worked. 0.6 rather than
   1.0 leaves room for drones that break the rule when it costs too much, for
   mid-climb encounters, and for the timed search's own choices. It is the
   same margin ADR 0014 left between H1a and H1b.
3. **The halo arm is in.** It is the obvious 2D answer to a one-cell residue,
   and a reviewer will ask about it. If it wins, the finding is "a wider table
   suffices", which is cheaper and still a result. Leaving it out to protect
   the item's story would be the wrong reason.
4. **Frontend: the minimal wiring only.** `schema.py` and `types.ts` must
   change together anyway (invariant 2), so the type change plus an altitude
   readout in the tooltip and fleet panel and layer checkboxes in the NFZ
   dialog are done with the backend. Visual polish (marker styling, any
   layer view) stays Ekansh's.

## Implementation notes (2026-10-20)

Choices made while building it that the sections above did not settle:

- **`low_factor` is 3.0, not the gate's 2.0.** The gate assumed one break-even
  length for every leg, but westbound legs climb two layers (~32 cells of
  energy there and back). At 2.0 a westbound leg would stay low up to ~32 cells,
  where Finding 37 shows `A` falling to 50–61%. At 3.0 the westbound break-even
  is the gate's 16 cells, and the eastbound one drops to ~8. `A` is flat below
  16, so this buys nothing more for eastbound legs and costs some energy (the
  gate prices the 8-cell row at up to +44%). The one-cruise-layer arm keeps 2.0,
  because there every climbing leg climbs one layer.
- **`heading_factor` is 1.0, not 0.5.** At 0.5 a westbound leg of 16–31 cells
  was cheaper on L1, against the rule, than on L2 (1.5n + 16 against n + 32).
  At 1.0, L2 wins for every westbound leg long enough to climb.
- **Physical and search cost are split in `Path`.** `cost` is what A*
  minimised, and `flight` is `Grid.flight_cost` of the same cells (None when
  flat). Bids, the sortie floor, preemption's choice of drone and the
  reservation detour all read `flight_cost`. The timed search already
  tracked distance flown apart from search cost, so it carries physics through
  `Grid.edge_flight`.
- **A drone changes altitude before flying level.** `drone.advance` closes the
  height gap to a waypoint's layer first (`ticks_per_layer` per layer, counted
  into `climb_ticks` when going up), then flies the horizontal part. This only
  matters on a replan mid-climb. `route_slots` gets the same timing from the
  drone's continuous `alt`.
- **Arrival needs the right altitude.** `is_at` checks `alt` against the cell's
  layer, or a drone cruising over its asset would start inspecting at 60 m, and
  one over its pad would start charging.
- **Level approach does not apply inside the zone.** A drone that replans while
  already within `approach_cells` of the asset, off L0, is allowed to descend
  where it is. Otherwise no route would exist and the task would be dropped.
- **No layer checkboxes in the dashboard.** There is no NFZ dialog to put them
  in (a zone is a drawn rectangle). The client now omits `blocked_layers`, so
  a manager zone blocks every layer. The fleet panel shows altitude in metres.
- **Halo** grows only what a drone publishes. Its own clash check still uses
  its bare route, so drones are kept a cell apart from each other, never from
  themselves.
