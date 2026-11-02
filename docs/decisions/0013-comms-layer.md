# 0013 — Comms layer: range-limited links, component-local auctions, delayed reports

**Status:** accepted 2026-10-13 (design and H1–H3 thresholds confirmed by Ekansh); §9 gate passed (Finding 28); first campaign hit a stranding defect, fixed with a lost-link return (Finding 29); campaign: H1, H2, H3 all pass (Finding 30), unchanged at 20 seeds (2026-10-19) · **Date:** 2026-10-13 · **Implements:** the comms part of Step 6 (`Initial-Plan.md` §Communication layer); the rest of Step 6 stays deferred

## Context

Every drone currently knows everything, instantly: every open task, every peer,
every result. The auction is decentralized in form only. Each tick it collects
bids from the whole fleet and resolves them in one place, which is exactly what
a central dispatcher would do. A reviewer will notice. The paper's
"decentralized" framing needs a model where knowledge travels over links that
can fail.

The seam was planned as a filter on `build_observation()` (ADR 0003: "Adding
dropout later means filtering `peers`, nothing else"). **That turns out to be a
no-op.** No shipping policy (`arbitrary`, `nearest`, `fixed`, `urgency`) reads
`Observation.peers`, `open_task_count` or `fleet_mean_battery`; only the unused
`bidding/features.py` does. Filtering them would give a comms campaign in which
every condition ties full comms. That would be correct and also meaningless.

Comms affects coordination in three places the observation does not cover:

1. **Who hears about a task.** A drone cannot bid on a task it was never told about.
2. **Who takes part in which auction.** Drones that cannot reach each other
   cannot resolve conflicts, so two of them can claim the same task.
3. **When results reach ground.** An inspection resets the manager's belief only
   once the report arrives. Until then the asset still looks stale.

Geometry, from the defaults: the map is 200×200 cells with bases at (50, 100) and
(150, 100), and `comms_range_cells` is 60. Two discs of radius 60 cover roughly
half the map, and the corners are about 112 cells from the nearest base. At the
default range, relaying through other drones is what keeps the far half of the
map in contact. So the layer is likely to matter, but the gate (§9) checks that
before anything is built.

## Decision

### 1. The graph

Nodes are the live (non-grounded) drones plus **ground**: the two bases, joined
by an assumed wired link into a single node. Each tick there is an edge between
two nodes when they are within `range_cells` (2D Euclidean, cells) and the link
survives dropout. A drone docked or charging at a base is always connected to
ground. Docking is a full sync, which bounds staleness to the time since the
last base visit, as `Initial-Plan.md` requires.

**Dropout** happens per link per tick with probability `dropout`. It is decided
by a blake2b hash of `(seed, tick, node_a, node_b)` compared with `dropout`, not
by a draw from any stream. Positions depend on the policy, but whether a given
link would fail at a given tick does not, so every policy faces the same
"comms weather". This follows ADR 0007 and the trust streams (ADR 0012).

**Delivery** is by connected component, recomputed each tick by BFS over 11–16
nodes. Networkx is not needed. A message reaches every node in its sender's
component within the same tick (multi-hop relay, no per-hop latency). With
`relay=False`, only direct links count, as the ablation in §8.

### 2. Task knowledge (traffic: event)

Ground creates tasks as it does today, from its own belief. A new task is known
to every drone in the ground component that tick. A drone outside learns of it
when it joins any component in which some node already knows it (gossip, so
drone-only components can pass tasks along). A drone bids only on tasks it
knows. Manager priority boosts and region flags are ground events and travel
the same way.

### 3. Component-local auctions (traffic: request-response)

The auction runs **once per connected component**, over that component's
members and the tasks it knows and believes open. Inside each component nothing
changes. The order is still floor → planner → policy, the policies are
unchanged, and `auction.resolve()` is unchanged. With full comms there is a
single component, so this is the current auction exactly.

The same applies to commitment (ADR 0011). Preemption can only pull a drone
that knows the urgent task. The reserve counts free drones in the deciding
component, not the whole fleet.

### 4. Conflicts on contact

Two components that cannot reach each other can award the same task. So can a
drone-only component and a ground that has not heard of the first award. When
the claimants' knowledge meets in one component, **the higher bid keeps the
task**, with ties broken on drone id (the same rule as `resolve()`). The loser
drops it and bids again next tick. If the loser had already inspected the asset,
that inspection was a duplicate. This is the minimal consensus a decentralized
market needs. It is deliberately not CBBA (ADR 0001: no bundles, no
winning-bid vectors).

Counted: `conflicting_awards`, `duplicate_inspections`, `wasted_flight_distance`.

### 5. Delayed reports

An inspection is physically complete when the drone finishes on-station. The
drone is then free, and the sensing draw happens at that moment, so `sense_rng`
order is unchanged. The **report**, however, takes effect only when the drone is
in the ground component: the asset's belief reset, the task marked done,
anomaly resolution and trust cross-check outcomes. Until then ground sees the
task as assigned, so it does not generate a duplicate. Reports are delivered in
completion order.

All belief metrics (`final_mean_uncertainty`, `mean_risk_exposure`, etc.)
measure **ground's** belief, because that is what the manager acts on. Task
latency stays creation → physical completion, so it remains comparable with
earlier campaigns. A new `report_delay` (completion → delivery) is reported
alongside it.

### 6. Observation fields

`peers` is filtered to the drone's component. `open_task_count` and
`fleet_mean_battery` become estimates from what the component knows. No
current policy reads them. This is for fidelity and for any learned policy, and
the paper must not credit it with any effect.

### 7. Safety never depends on comms

The battery, the return threshold, `check_sortie()`, recall and the wind check
(which uses local sensing) are all per-drone decisions with no comms input. A
drone that has lost contact still goes home on time. This extends invariant 4.
The floor runs before the policy, and nothing safety-critical waits on a link.

### 8. Message overhead

Overhead is counted per tick by traffic type, as transmissions (flooding: each
node relaying a message transmits it once):

| Type | What | Cost model |
|---|---|---|
| heartbeat | position, battery, state, every live drone, every tick | 1 per drone, plus relays |
| event | task announcements, priority/region flags, conflict resolutions, reports, maintenance alerts | component size − 1 per message |
| request-response | bids to the component's auction and award replies | 1 per bid + 1 per award, plus relays |

**Departure from `Initial-Plan.md`:** the plan's third type was pull requests
for fine-resolution scan data. That depends on two-tier grid knowledge, which
is future work. The bid/award exchange is the request-response traffic this
system actually has, so it takes the slot. This is stated in the paper.

Reported as totals and per drone per tick, by type.

### 9. Gate before the build

This is the lesson from claim #1: measure first. A scratch run (with
Ekansh's go-ahead, on `nominal` and `anomaly`, full-comms behaviour, logging
only) records, for R ∈ {∞, 100, 80, 60, 40, 25} with relay on and off:

- the share of drone-ticks out of ground contact;
- the share of awards that would have gone to a drone out of ground contact.

**Rule:** choose the campaign's R values so they run from about 0% to at least
30% of drone-ticks out of contact. If even R = 25 with relay off leaves less
than 5% out of contact, the layer cannot matter at any plausible setting. In
that case it is recorded as a finding ("this fleet is dense enough that comms
never bind") and the build shrinks to §1, §2 and §8 only.

**Result (2026-10-13, Finding 28): passed.** With relay, the share of
drone-ticks out of ground contact is about 1 / 4 / 17 / 58 / 85% at R = 100 /
80 / 60 / 40 / 25. Relaying halves it at R = 60 (39% direct). Campaign ranges
are therefore {∞, 80, 60, 40, 25}. A base reaching 120 cells removes the effect
entirely (0% even with drones at 25), so **one symmetric range** applies to
drone–drone and drone–base links, and the unused `BaseStation.comms_range`
field is removed rather than wired in.

### 10. Experiment and pre-registered hypotheses

Scenarios `nominal` and `anomaly`. Policies `arbitrary`, `nearest`, and the best
commitment policy from `commitment_v2/`. A range sweep (from the gate) ×
dropout ∈ {0, 0.2}, relay on, plus a relay-off arm at the middle range. 10 seeds
per cell, extended to 20 for any cell the paper quotes. Trust is off, so the
two layers are not confounded.

Thresholds are to be confirmed by Ekansh **before** the campaign runs:

- **H1, graceful degradation:** at R = 60 and dropout 0.2, `nearest`
  completion in `nominal` is within 3 points of full comms.
- **H2, coordination survives:** at every swept R ≥ 40, `nearest` still beats
  `arbitrary` on completion in `anomaly` (p < 0.05).
- **H3, the commitment result survives:** at R = 60, preemption's
  anomaly-response gain over `nearest` is at least half its full-comms size.
- **Breakdown point (reported, not pass/fail):** the R at which duplicate
  inspections exceed 5% of all inspections.

## Alternatives rejected

- **Filter `build_observation()` only**, as the seam assumed. This is a no-op for
  every policy (Context). The stub comment in `policy.py` and the row in
  `architecture.md` should be corrected when this lands.
- **Full CBBA consensus.** Bundles are out of scope (ADR 0001), and consensus
  without bundles reduces to §4's merge rule.
- **A network simulator** (per-hop latency, queues, packet loss). A tick is too
  coarse for this to change anything, and it would make runs slow.
- **Per-drone stale grids** (no-fly edits reaching drones late; revisited in ADR
  0018, whose gate found it harmless at every quoted range, Finding 41). No campaign
  edits zones, and per-drone planner state would be costly. The planner keeps
  using the true grid. This is a disclosed optimism and future work.
- **Fine-resolution pull requests.** See §8. This waits on two-tier grid knowledge.

## Consequences

- **Off by default** (`CommsConfig.enabled = False`). Every existing campaign
  reproduces bit-identically. A stronger test: enabled with R = ∞ and dropout 0
  must also be bit-identical, which exercises the new code path.
- New invariant: comms draws are hashes, never stream draws (alongside invariant 5).
- New invariant: safety decisions take no comms input (§7, alongside invariant 4).
- `Drone` gains pending reports and known-task state. The tick loop runs the
  auction per component. `metrics.py` gains overhead, conflict and
  `report_delay` columns. `schema.py` and `types.ts` change only if overhead
  is streamed to the dashboard.
- Dashboard (optional, Ekansh's): the comm-range circles around bases from
  `Initial-Plan.md`, and greying out drones that are out of contact.
- Estimated size: one `comms.py` (graph, components, overhead) plus changes in
  `sim.py` and `metrics.py`, about 500 lines with tests. Space-time reservations
  (the next plan gap) would broadcast over this layer.

## Implementation notes (2026-10-13)

Choices made while building it that the sections above did not settle:

- **Knowledge model.** Each drone carries a view: the tick of the freshest
  ground ledger behind it and the task ids that ledger had open. In a component
  out of ground contact the freshest view wins, minus anything a member is
  pursuing or has inspected but not reported. Drones remember tasks, not other
  drones' claims. That is the stale knowledge conflicts come from.
- **Released claims.** A drone that drops a task out of contact (recall,
  preemption) cannot tell ground. Ground reopens the task at the drone's next
  sync. Exception: a **grounded** drone's claim is released at once, as if by a
  crash beacon. Otherwise it would block the task for the rest of the run.
- **Expired tasks.** If a task expired at ground while a drone ground could
  not hear was working on it, ground accepts the claim when the drone
  reconnects instead of wasting the work.
- **Duplicates.** A report on a task ground already has as done counts as a
  duplicate inspection. It still refreshes belief if it is newer than the last
  inspection, but it does not enter a trust cross-check.
- **Late belief.** A late report sets uncertainty to what has grown since the
  inspection. It does not apply if a newer inspection, or an anomaly raised
  after it, is already known.
- **Preemption** claims carry an infinite bid, so an urgent claim never loses a
  conflict to a routine one.
- **Still fleet-wide (ground-level):** the commitment policy's periodic
  decision (ADR 0011) and idle staging targets (ADR 0009) still read fleet-wide
  signals. These are settings broadcast from ground, not per-task knowledge. A
  disclosed simplification.
- **Overhead.** A broadcast costs one transmission per node in the component
  (flooding), or 1 without relay. Reports and conflict notices are unicast at
  the hop count to ground. New tasks are counted once, when announced. Gossip
  to drones that join later is not counted.
- **Off is untouched.** `_step_comms` returns at once. `topology is None` takes
  every original code path. The test suite checks that an unbounded range
  reproduces comms-off exactly, with trust, faults and preemption all active.
- **Lost-link return (added 2026-10-14, Finding 29).** An idle drone out of
  ground contact whose component knows of no open task repositions towards the
  nearest base. It stays IDLE and biddable, and stops when contact returns.
  Without it, drones stranded out of contact beside work they could not hear
  of. This is an operational rule placed like the floor (before the idle
  policy), and the one documented exception to "nothing moves an idle drone
  except `IdlePolicy`". The first campaign, run without it, is
  `data/runs/comms_v1/` and is not citable.
