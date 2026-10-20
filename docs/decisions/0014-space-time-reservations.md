# 0014 — Space-time reservations and the separation-conflict metric

**Status:** proposed 2026-10-14; thresholds set 2026-10-15 (Ekansh delegated them, reasoning in "Thresholds and why"); gate passed 2026-10-15 at the default fleet (Finding 31); built 2026-10-15 (`9f54a42`); campaign 2026-10-17 (Finding 32): H1a and H2 pass, H1b fails (23-25% vs 70%: the residue is drones one cell apart), H3 mixed; extended to 20 seeds 2026-10-19: H1b 21-23%, H3 passes for both policies (weak) · **Date:** 2026-10-14 · **Implements:** the reservations part of Step 6 (`Initial-Plan.md` §Path planning, "cooperative deconfliction via space-time reservations"), and the collision-rate metric from its evaluation list

## Context

`Initial-Plan.md` promises cooperative deconfliction: drones publish the
(cell, time) pairs they are about to occupy, and other drones plan around
them. It also lists collision rate as an evaluation metric. Neither exists in
the running system.

What is there today:

- `grid.py :: ReservationTable` is a real `(cell, tick) → drone_id` dict with
  `is_free / reserve / release_drone / expire_before`. Its docstring still says
  STUB, and `docs/architecture.md` still lists `is_free()` as "always `True`".
  Both are out of date.
- `planner.py` checks the table during A* only when `plan()` gets a
  `drone_id`. **None of the seven call sites in `sim.py` pass one**, and nothing
  ever calls `reserve()`. The table is inert.
- No metric counts drones coming close to each other.

The existing reservation branch in the planner is **not correct** and would
have to change even if it were wired in:

1. **Time is counted in steps, not ticks.** It computes arrival as
   `start_time + steps + 1`. But drones move continuously at `speed = 2.0`
   cells/tick (`drone.advance`), and a diagonal step is 1.414 cells. So a
   drone reaches its k-th waypoint at about `ceil(distance_k / speed)`, not at
   k. The table would hold reservations for ticks the drone is not there.
2. **It cannot wait.** The closed set is keyed by cell, not (cell, time). A
   cell that is reserved at the one tick the search first reaches it is
   dropped for good. The search can only detour, never hover, and it can
   report "unreachable" when a one-tick wait would have done.

`test_planner.py:148` pins the current behaviour with a step-indexed example,
and that test will need rewriting.

Geometry: ten drones on a 200×200 map is sparse. A cell is
`cell_size_deg = 0.00018`°, about 20 m. Conflicts, if there are any, will
cluster where routes converge: the two bases and the approaches to them, and
assets that several drones visit in turn. That is why the gate (§7) comes
before the build. If conflicts are rare at this density, reservations have
nothing to show.

## Decision

### 1. What counts as a conflict

"Collision" overstates it: two drones in one 20 m cell are a **loss of
separation**, not a crash. The paper says *separation conflict*, and the metric
is named that way.

Primary, **continuous closest approach.** Each tick, every drone moves along a
straight line (or a short polyline through waypoints) from its old position to
its new one. For each pair of airborne drones, compute their minimum distance
over the tick, treating both as moving at constant velocity along their
segments. A pair is in conflict on that tick if this distance is below
`separation_cells` (default 1.0, about 20 m). With 10 drones that is 45 pairs a
tick, cheap enough to run always.

This is the primary metric because at 2 cells/tick a sampled check misses
things. Two drones can cross through each other between samples, and a
same-cell-at-end-of-tick test would never see it.

Secondary, **discrete, matching what the table can prevent:** same cell at the
same tick, and swaps (A goes c→d while B goes d→c in one tick). These are
the textbook vertex and edge conflicts from multi-agent path finding. Reporting
both shows how much of the continuous number a cell-level table can address at
all.

Sensitivity: the same count at 0.5 and 2 cells is reported alongside, so no
conclusion hangs on the choice of 1.

**Exempt:** drones that are on the ground: CHARGING, GROUNDED, or IDLE within
0.5 cells of a base (sitting on a pad). A base is assumed to have several pads,
and landing slots are out of scope. Everything else counts, including a
drone descending onto its base, approach corridors, asset cells and open
airspace.

**Counted as events, not ticks.** A pair that stays in conflict for 30
consecutive ticks is one event. Reported:

- `separation_events` per 1000 airborne drone-ticks;
- `separation_pair_ticks` (exposure);
- the split by where it happened: *base zone* (within 5 cells, about 100 m, of
  a base), *asset* (within 1 cell of an asset), or *en route*.

The location split is what tells us whether this is a base-approach problem,
which a landing sequence would solve better than reservations, or a
general-airspace one.

### 2. Time model

Reservations are indexed by **tick**. A drone that starts a path at tick `t0`
is in waypoint `k` during the ticks its position passes through that cell:
from `t0 + floor(d_{k-½} / speed)` to `t0 + ceil(d_{k+½} / speed)`, where `d`
is the cumulative Euclidean distance along the path. Because `speed` is 2,
one tick usually covers two cells, so a drone reserves every cell it passes
through, not only the ones it ends a tick on.

Wind does not change ground speed (`drone.advance` reads only `speed`), so this
schedule is exact until the next replan. The planner computes arrival time
from the accumulated distance divided by `speed`, not from a step count.

### 3. Search: windowed cooperative A* with a wait action

Use the WHCA* scheme (Silver, *Cooperative Pathfinding*, AIIDE 2005), the
standard decentralised-friendly form of prioritised planning:

- The search state is `(cell, t)` for the first `window_ticks` (default 20)
  ticks of the route. Past the window it falls back to plain spatial A* with
  `t` ignored. Reservations further ahead than about 20 ticks are mostly
  fiction anyway, because routes get replanned.
- **Wait** is an action: stay in the cell for one tick. It costs one tick of
  `drain_move` (the drone stays MOVING), and its step cost in the search is `wait_cost` (default 1.0).
  This lets a drone hover briefly instead of taking a long detour.
- The heuristic stays octile distance, which is still admissible.
- A drone reserves the cells its route occupies inside the window. It
  **re-reserves** when the window is half used up, or on any replan. Each
  re-reservation calls `release_drone` first.
- A drone inspecting on station reserves its asset cell for the remaining
  inspection ticks, capped at the window. It is hovering there, and others
  should route around it.

**Priority** is the order in which drones plan within a tick, which is the
sim's existing deterministic order. A drone that plans earlier has priority.
That is plain prioritised planning. It is incomplete in theory, and a stated
limitation.

### 4. Where reservations apply

| Call site (`sim.py`) | Reservation-aware? | Why |
|---|---|---|
| `_auction_round` (bid costing) | **no** | Bids stay spatial estimates. This keeps the per-tick plan cache, keeps every policy comparison as it is, and makes bids independent of the order in which drones planned. |
| `_assign` (award) | yes | The awarded route is the one the drone flies. |
| `_step_preempt` | yes | Same. |
| `_step_replan` | yes | Same. |
| `_lost_link_return`, `_anticipate` | yes | Idle repositioning shares the airspace too. |
| `_force_return` | yes, **with fallback** | See §5. |

A bid can therefore be slightly optimistic: it assumes an unobstructed route.
Reported as `reservation_detour` (realised minus planned distance) and
`reservation_wait_ticks`, so the size of that optimism is visible.

### 5. When the table blocks a drone

If the windowed search finds no route within `max_expansions`, the drone
**takes the plain spatial route without reservations**, and
`reservation_failures` counts it. It never abandons a task, refuses a return,
or grounds itself because of the table.

Safety: reservations sit *below* the floor and never block it, which extends
invariant 4. A forced return always gets a route. Waiting costs battery,
and the sortie floor (`check_sortie`) uses a spatial estimate, so the wait
budget eats into the floor's margin. Two guards:

- waits are capped at `max_wait_ticks` (default 5) per window;
- a RETURNING drone below `return_threshold + margin` plans with
  `wait_cost = ∞` (detours only, no hovering).

The campaign reports groundings. Any increase over reservations-off is a
defect to fix, not a result (the Finding 19/29 pattern).

### 6. Reservations over the comms layer

When comms are enabled (ADR 0013), reservations travel in the **heartbeat**. A
drone sees the reservations of drones in its own connected component and no
others. The table stays global, but `is_free` takes the set of drone ids
visible to the planner, and holders outside that set count as free.

This is the realistic failure mode: two drones out of contact cannot
deconflict, and the metric should show it. Each conflict is tagged *visible*
(both drones in one component at plan time, so the table should have caught
it) or *invisible* (different components). The visible count measures the
mechanism, and the invisible count measures comms.

**Replan on contact.** When a drone first sees a reservation that clashes with
its own reserved window (because the other drone has just come into its
component), it replans at once instead of waiting for its half-window
re-reservation. The check is cheap: a set intersection over ~40 entries.

A useful consequence of the geometry: two drones that could clash within the
window are at most `2 × speed × window_ticks` = 80 cells apart, and by the
half-window re-reservation at most 40. So at R ≥ 40 they almost always share a
component before it matters. **Comms should rarely defeat reservations, because
separation is a local problem.** Only short ranges or heavy dropout should
show invisible conflicts. That is a prediction, and §8's arms test it.

Overhead: no new transmissions, since reservations ride on the existing
heartbeat. The payload grows, and is reported as mean reserved entries per
heartbeat. With comms off, every drone is visible.

### 7. Gate before the build

Same rule as ADR 0013 §9: measure first. A scratch run, logging only, with
Ekansh's go-ahead and 4 workers. Reservations off, comms off, `nearest`, on
`nominal`, `anomaly` and `energy_scarce`, with `drones.count ∈ {10, 20, 30}`.
It records §1's metrics and the location split, plus route durations and route
lifetimes (ticks until the next replan) to check the window default. 27 runs
of 4000 ticks (3 scenarios × 3 fleet sizes × 3 seeds).

**Rule.** "Events" means separation events at 1 cell, outside the base zone,
averaged per 4000-tick run:

- **Test density** = the smallest fleet size (10, 20, 30) with **at least 5
  events per run** in `nominal` or `anomaly`. If that is 10, the campaign runs
  at the default fleet. If it is 20 or 30, the campaign is a **density sweep**
  {10, that size, 30}. "Reservations matter once the fleet is dense enough" is a
  fine result.
- If no fleet size reaches 5, record it as a finding ("this airspace is too
  sparse to need deconfliction at these fleet sizes"). The separation metric
  still ships, since it is cheap and the plan promised it. The reservation
  build shrinks to fixing §2 and the search, behind a flag, with no campaign.
- If **more than 70%** of all events (base zone included) are in the base zone
  at the test density, stop and discuss before building. A landing sequence
  may be the right tool, not a general table.
- If route lifetimes have a median under 10 ticks, `window_ticks` drops to the
  median lifetime. Reserving further ahead than a route survives only blocks
  others.

### 8. Experiment and pre-registered hypotheses

Policies: `nearest`, and the best commitment policy from `commitment_v2/`.
Scenarios: `nominal` and `anomaly`, plus whatever density the gate picks.
Arms: reservations off / on, × comms {off, R = 40 with dropout 0.2, R = 25}.
R = 40 is where ADR 0013 found breakdown, and R = 25 is the stress case. 10
seeds per cell, 20 for any cell the paper quotes. Trust off.

The gate (Finding 31) fixed the fleet at 10 drones. H1 and H3 are tested on
`anomaly`, because `nominal` has only 1–3 events per run, too few to show a
reduction. `nominal` serves H2 (cost) only.

Pre-registered. Fixed before the campaign runs and not revised after:

- **H1a, the table works (correctness):** with comms off, discrete vertex +
  swap conflicts fall by **≥ 95%**. These are what the table forbids by
  construction, so a miss here is a bug, not a result.
- **H1b, it matters (headline):** with comms off, continuous separation events
  fall by **≥ 70%**, with p < 0.05 (paired by seed, Wilcoxon).
- **H2, it costs little:** with comms off, completion is within **1 point**
  of reservations-off, mean task latency rises by **≤ 5%**, and groundings do
  not rise at all.
- **H3, it survives comms loss:** at R = 40 with dropout 0.2, the event
  reduction is **at least half** its comms-off size.
- **Reported, not pass/fail:** R = 25, visible vs invisible conflicts, wait
  ticks, detour distance, `reservation_failures`, and the 0.5- and 2-cell
  sensitivity counts.

## Alternatives rejected

- **Wire in the current branch as it is.** Wrong time index, and no wait
  action (Context).
- **Reserve during bidding.** Bids would depend on the order in which drones
  planned, and policy scores would change. That reopens every comparison in
  `baselines_v4/` and `commitment_v2/` for a deconfliction feature. It also
  defeats the per-tick plan cache, and the auction is the hot path.
- **Reserve full routes, no window.** Routes run up to ~150 ticks. Far-future
  reservations are stale by the time they matter, and they over-constrain
  everyone else. The window is the standard fix.
- **Conflict-based search (CBS).** Optimal, but centralised and exponential
  in the worst case. It contradicts the decentralised framing.
- **Reactive avoidance (ORCA / velocity obstacles).** Suits continuous motion
  and is arguably what real UAVs do, but it is not what the plan describes and
  it would bypass the planner entirely. Future work, and a fair comparison
  point to cite.
- **Altitude separation.** That is 2.5D, which is conditional on this ADR
  going smoothly (roadmap). Reservations are its prerequisite, not its
  substitute.

## Consequences

- **Off by default** (`ReservationConfig.enabled = False`). Every existing
  campaign reproduces bit-identically, and `ReservationConfig` joins
  `SimConfig` with dotted-path overrides (`reservations.enabled`).
  Stronger test: enabled with `window_ticks = 0` must also be bit-identical
  to off. The separation metric is computed in both cases. It is read-only,
  so it cannot change a run.
- **No randomness.** Priority order and tie-breaks are deterministic, so
  there are no stream draws and invariant 5 holds trivially.
- **Invariant 4 extended:** reservations never block the floor or a forced
  return (§5).
- `planner.py`: a time-aware search (`(cell, t)` states inside the window,
  a wait action, distance/speed timing). `grid.py`: `is_free` gains a
  visible-holder set. The table is small (≤ 30 drones × ~20 ticks × ~2 cells),
  so the dict rebuild in `release_drone` / `expire_before` is fine. Switch to
  per-tick buckets only if profiling says so.
- `sim.py`: the call sites in §4, re-reservation at half-window, and inspection
  holds. `metrics.py`: the separation, wait, detour and failure columns.
- Docs: drop the stale stub row in `architecture.md`, fix the
  `ReservationTable` docstring, and rewrite `test_planner.py:148` for tick
  timing.
- Dashboard (optional, Ekansh's): mark separation events on the map, and
  show the selected drone's reserved cells. A streamed schema change means
  `schema.py` and `types.ts` change together.
- Estimated size: about 400 lines with tests, plus the gate script. Budget half
  a day for an operational defect, as every layer so far has had one.

## Thresholds and why

Ekansh delegated these on 2026-10-15. Each is tied to something checkable
rather than picked for a likely pass.

- **Separation = 1 cell (~20 m).** This is the planning resolution. The table
  cannot tell apart anything finer than a cell, so a smaller threshold measures
  something the mechanism cannot address. There is no settled drone-to-drone
  separation standard for small UAS to borrow, so the paper states this as a
  modelling choice. The 0.5- and 2-cell counts show the conclusion does not
  depend on it.
- **Exempt only drones on a pad.** Exempting a radius would hide exactly where
  conflicts are most likely, the base approaches. The 5-cell base zone is a
  reporting split, not an exemption.
- **Gate: 5 events per run.** This is about statistical power, not
  significance in the everyday sense. With 10 seeds, a baseline of 5 events
  per run is 50 events per arm, and a 70% cut leaves about 15. A paired test
  detects that easily. At 1–2 events per run, most seeds would read 0 vs 1, and
  no reduction could be shown however well the mechanism worked.
- **70% base share stops the build.** Above that, reservations would mostly be
  doing a landing sequencer's job. That is a different, simpler mechanism, and
  the paper should not present it as airspace deconfliction.
- **H1a ≥ 95%, not 100%.** A drone that falls back to the unreserved route
  (§5), or is beaten by a priority inversion, can still produce a cell-level
  conflict. A gap above 5% means the planner or the timing is wrong.
- **H1b ≥ 70%, below H1a.** Even a perfect table only prevents conflicts that
  are visible at the cell level. Diagonal crossings and the moments right after
  takeoff fall in the continuous-only gap. WHCA*-style results in the
  literature are near-total on grid conflicts, and 70% leaves room for this
  gap. The gate's vertex/swap-vs-continuous ratio shows how big it is before
  the campaign.
- **H2: 1 point / 5% / zero groundings.** The same cost bar the earlier layers
  used. Detours in an open 200×200 map should be a few cells. Any grounding
  increase is a Finding 19/29-style defect.
- **H3: half the comms-off reduction at R = 40, dropout 0.2.** Per §6's
  geometry, this should pass easily. Pre-registering it means a *failure* would
  be informative, pointing to stale reservations rather than range. R = 60 was
  dropped from the arms because, by the same geometry, it cannot differ from
  comms-off.
- **Window = 20 ticks, waits ≤ 5.** A 20-tick window is 40 cells of look-ahead,
  enough to see a head-on approach (closing at 4 cells/tick) 10 ticks out even
  just before re-reservation. A waiting drone stays MOVING and pays `drain_move`,
  so five waits cost 0.06 battery points (0.4 in `energy_scarce`), which is
  negligible against the floor's margin. The gate's route-lifetime check (§7) can shorten the window.

## Implementation notes (2026-10-15)

Choices made while building it that the sections above did not settle:

- **One rolling step instead of per-site hooks.** Step 2c (`_step_reservations`)
  goes through the drones in id order. Each drops its claims, recomputes them
  over the window from its current path, and reserves them. That one step
  covers the rolling window, inspection holds, hovering drones and cleanup of
  dropped routes. §3's "re-reserve at half-window" became "re-reserve every
  tick", which is simpler and cheap (≤ 10 drones × ~40 entries).
- **Replan on clash, first come first served.** If a drone's recomputed
  *route* claims clash with a claim it can see, it replans. A clash on its
  *destination* (someone hovering on the asset) cannot be flown around, so it
  does not trigger a replan. Only a different route counts as a replan,
  so a drone whose search finds nothing better keeps its route instead of
  churning `path_rev`. This is also §6's replan-on-contact: a drone that comes
  into a component sees the new claims at its next 2c.
- **Every route a drone is given is reserved at once** (`_reserve_now`: award,
  replan, staging, lost-link, forced return), so drones planning later in the
  same tick see it. Bids and preemption's candidate pricing stay on the plain,
  cached planner.
- **Waits are repeated waypoints.** `drone.advance` hovers one tick on a
  waypoint equal to the one before it. Whether the first waypoint is a hover
  is fixed when the route is planned (`Drone.path_origin`), never read off
  the drone's rounded position. Otherwise a plain route would hover whenever
  rounding moved a drone into its next cell early, and reservations-off would
  stop reproducing.
- **A slot is the motion of one tick.** Slot k is the interval [k, k + 1),
  which the movement step of tick k + 1 flies. Search, claims and the table
  all use `planner.occupancy()` / `route_slots()`, so they cannot disagree.
- **A returning drone never hovers** (`max_waits = 0`), at any battery level.
  This is simpler and stricter than §5's threshold. Detours in an open map are
  a few cells.
- **Multiple holders per slot.** Out of contact, two drones can both claim one
  slot. The table keeps both, and each is blind to the other through
  `visible`. With comms off, everyone is visible.
- **Invisible conflicts** are tagged by comms component at the tick of the
  conflict, not at plan time. That is cheaper, and the same in practice, given
  re-reservation every tick.
- **Pads** (base cells) are never claimed or checked, as §1 exempts them.
- **Off is untouched.** `_step_reservations` and `_reserve_now` return at once,
  `_fly_route` returns the plain route, and the separation tracker only reads
  positions. Tested: `window_ticks = 0` reproduces off exactly.

## Addendum (2026-10-20): the halo becomes the default

ADR 0016's campaign (Finding 38) ran a control arm in which every claimed cell
also claims its 8 neighbours on the same layer (`reservations.halo`). On
`anomaly` it cut separation events 98% against this ADR's one-cell table
(10.9 → 0.2 per run for `nearest`, 10.4 → 0.2 for `urgency+preempt`, 20 seeds),
with completion, latency and energy all within 0.2%. Its price is ~11–13
detour cells and ~5–6 hover ticks per run. That closes exactly the residue H1b
failed on: drones passing one cell apart.

So `ReservationConfig.halo` now defaults to **True**: turning reservations on
gets the halo. Reservations themselves stay off by default, so the default
world is unchanged.

- **Finding 32 stands as the pre-registered result.** H1b failed at 70% and is
  reported that way. The halo was a reported arm of a later campaign, not part
  of this ADR's pre-registration, and is written up as the follow-up fix, never
  as rescuing H1b.
- **Reproducibility:** `configs/reservations.yaml` and `configs/altitude.yaml`
  pin `reservations.halo: false` on every arm that ran without it, so both
  campaigns still re-run bit-identically.
- The halo grows only what a drone publishes; its own clash check uses its
  bare route (ADR 0016 Implementation notes).
