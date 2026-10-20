# 0017 — CBBA task bundles: planning past the current task, gated on a measured ceiling

**Status:** proposed 2026-10-20; open decisions delegated by Ekansh the same day (taken as recommended, see the end); gate passed narrowly 2026-10-20 (Finding 39: `C` = 10.7% in nominal and energy_scarce, ~2% in `anomaly`, so the room is where the fleet has spare capacity) · built 2026-10-20 (see Implementation notes; greedy reproduces its references, and `bundle_max = 1` reproduces greedy) · campaign 2026-10-20 (Finding 40): H1–H3 pass (replan cuts latency 16–24% where the fleet has slack, nothing under saturation, at no cost), H4 fails (firm ≈ replan in anomaly_scarce); exploratory: firm tails nearly double latency in `anomaly`, 20/20 seeds. Bundles of 2 already give the whole effect. Off by default · **Date:** 2026-10-20 · **Implements:** roadmap buffer item 13 (`Initial-Plan.md` "CBBA-style bidding with bundle bids"; ADR 0001's deferred `CBBAAuction`)

## Context

ADR 0001 built a greedy single-task auction and deferred CBBA (bundles plus
consensus) to Step 6. Step 6 closed with CBBA in Future Work. It was reopened
on 2026-10-19 to answer the reviewer question "why not CBBA?" with data. It is
not a novelty claim (ADR 0005).

**What exists.** `Drone.bundle` is a list that is always `[current_task_id]`
or empty. `Observation.self_bundle_size` and the `bundle_size` feature read it,
and `DroneFrame.bundle` / `types.ts` already carry it. Nothing builds a bundle.

**What CBBA could add here, and what it could not.** Two things in this
simulation limit the room:

1. **Greedy already chains tasks.** A drone that finishes an inspection bids
   on the next tick from where it is, and wins the nearest task (or the most
   urgent one, for `urgency`). This is a sequential greedy tour built on line.
   It uses fresher information than a bundle, which was planned earlier.
2. **Winner determination is not the bottleneck** (Finding 34). Per-tick
   rounds almost never offer a matching choice, so better allocation of the
   *current* round adds nothing.

A bundle changes one thing: **a busy drone can claim work it will reach after
its current task.** Greedy can never do that, because only free drones bid.
So greedy loses whenever a free drone is sent far to a task that a busy drone
would have reached sooner by finishing its current inspection and flying a
short hop. Nothing else separates the two. This is measurable on today's code
(§7), before anything is built.

There is room for this in the saturated worlds. In `anomaly`, `nearest`'s
mean latency is 94.7 ticks, of which **58.9 are waiting** for a drone to come
free (`baselines_v4/anomaly__nearest__s1`). The backlog exists. The question
is whether planning over it beats taking the nearest task on release.

**Consensus adds nothing on its own here.** Within a comms component messages
arrive instantly (ADR 0013), so every member has the same information. Under
that condition, and with a score that has *diminishing marginal gain* (DMG),
CBBA converges to the solution of the centralised **sequential greedy
algorithm** (SGA) (Choi, Brunet & How, *Consensus-Based Decentralized
Auctions for Robust Task Allocation*, IEEE T-RO 25(4), 2009). Simulating the
message rounds would reproduce the SGA result and only cost time.

## Decision

### 1. What "CBBA" means in this codebase

A new resolver `auction.resolver = "cbba"`, spec part `+cbba` (as `+optimal`
is today). Within each auction group (one per comms component), it computes
CBBA's converged allocation directly, by SGA over bundles:

1. Each participant (§4) starts from its *projected end state*: the cell
   where its committed work ends, how many ticks that work takes, and the
   battery it will have left.
2. Every participant prices appending each open task to the end of its
   bundle (§2), the safety floor first (§3).
3. The single highest append over all participants wins. That participant's
   end state moves to the task, and only its own candidates are re-priced.
4. Repeat until no feasible append is left, or every bundle has
   `auction.bundle_max` tasks (default **3**).

With `bundle_max = 1` and only free drones taking part, this is exactly
`resolve()`. That is tested, and it is the bit-identity guarantee for the
spec part.

**Append-only, not best-position insertion.** Standard CBBA inserts each task
at its best position in the path. Append keeps the DMG argument below short
and the cost low: one A* per (participant, task) per append, against one per
insertion point. Insertion is named as the variant not built.

**Message cost** is still counted (ADR 0013 §8): one bundle broadcast per
participant per consensus iteration, with the iterations bounded by the
number of appends. It is reported, not tested.

### 2. A bundle bid goes through `BidPolicy`

Invariant 3 holds: every append is priced by `policy.score()`.

The policies price distance only (`nearest` and `urgency` score
`-path_cost`), with no notion of *when*. A bundle bid priced from the end of
the bundle by distance alone would let a busy drone, 3 cells from a task but
60 ticks from free, beat an idle drone 20 cells away. So `BidContext` gains
one field:

- **`lead_cells: float = 0.0`**: the committed work ahead of this leg, in cells
  of level flight (`ticks × speed`). That is the remaining route, the
  remaining inspection and every earlier bundle task. Zero for a free drone.

`nearest`, `urgency` and `fixed` price `path_cost + lead_cells`, which is the
**arrival time** in cells. `arbitrary` is unchanged. With `lead_cells = 0`
every existing bid is bit-identical. The projected `Observation` reports the
end state: `self_pos` = end cell, `self_battery` = projected,
`self_bundle_size` = current length. A policy still sees only what a drone
could know.

**DMG holds** for append-only bundles under this score. Appending task k
before task j changes j's arrival from `lead + d(end, j)` to
`lead + d(end, k) + inspect_k + d(k, j)`. A* distances obey the triangle
inequality, so that is never earlier, and j's bid never rises as the bundle
grows. The `urgency` bonus is constant per task. So SGA's result is CBBA's
result, and the paper can say "CBBA" without qualification. One caveat for
the writeup: with altitude on (ADR 0016), `flight_cost` is the physical cost
of a preference-optimal path, so it is not a strict metric. Bundles are
evaluated flat.

### 3. The safety floor covers the whole bundle

Invariant 4, checked before the policy for every append:

- `check(obs, task)` on the drone's *current* battery and wind, as today.
- `check_sortie(battery_now, committed_energy + leg + inspection)`: the
  whole bundle up to and including this task must end above
  `return_to_base_battery`.

No penalty term. A bundle the battery cannot finish is not offered.

### 4. Who takes part

- **Free drones**, as today (same topping-up rule, service withdrawal and
  `exclude_drones`).
- **Busy drones**: MOVING to or INSPECTING a task, with fewer than
  `bundle_max` tasks in their bundle, not in service, and not under a forced
  return. Their end state starts at their last bundle task.
- RETURNING, CHARGING (below the leave threshold, except for urgent work) and
  grounded drones do not, as today.

### 5. Commitment semantics

The *head* (the task being flown to or inspected) is committed exactly as in
greedy. Preemption (ADR 0011) can pull a routine head. Abandonment,
preemption, a forced return or grounding **release the whole bundle**.

On completing the head, the drone **starts toward the next bundle task in the
same tick**: no auction gap.

The *tail* (later tasks, not yet being flown to) has two settings,
`auction.bundle_commit`:

- **`replan`** (default): at each auction every unstarted tail task goes back
  in the pool and the bundles are rebuilt. A tail is a plan, not a promise.
  This is how CBBA is run in dynamic task allocation (re-auction on change),
  and it can never hold a task away from a better-placed drone for longer
  than a tick.
- **`firm`**: a tail task is held until the drone reaches it. Only §5's
  releases free it. This is *more* commitment, the opposite direction to
  preemption.

`firm` is the arm that ties this item to claim #1. Preemption showed that
letting go of routine work pays (Findings 16, 18, 35). `firm` asks whether
committing further ahead costs. If it does, both results point the same way.

Tail tasks are ASSIGNED to the drone (status and `assigned_drone_id`), so the
dashboard, the comms ledger and preemption see them as taken. The reserve
(ADR 0011) applies only to awards that start a free drone, because an append
to a busy drone takes no free drone away.

### 6. Off by default

`resolver = "greedy"` stays the default, and the `cbba` code path is reached
only through the spec part or config. `Drone.bundle` stays `≤ 1` unless
`cbba` is on (the guard in `test_sim.py` becomes conditional). Every earlier
campaign reproduces bit-identically, and this is tested as in ADR 0014.

### 7. Gate before the build

Measure the ceiling first (the ADR 0009/0010 lesson, as in ADR 0016 §8). A
scratch run on today's code with your go-ahead, read-only, 8 workers:

| Policy | Worlds | Reference for the repro check |
|---|---|---|
| `nearest` | nominal, anomaly, anomaly_sparse, energy_scarce | `baselines_v4/`, `commitment_v2/` |
| `urgency+preempt` | anomaly, anomaly_sparse, anomaly_scarce | `commitment_v2/` |

5 seeds each: 35 runs × 4000 ticks.

A hook on `_assign` sees every award to a free drone (preemptions excluded).
For each one it computes, for every busy drone that §3 and §4 would admit:

- `eta_busy` = remaining route ticks + remaining inspection ticks + the A* hop
  from its current task to this one;
- `eta_winner` = the winner's route ticks.

If some busy drone's `eta_busy < eta_winner`, a one-step bundle would have
reached the task sooner. The **saving** is the difference for the best such
drone.

**Ceiling** `C` = Σ savings / Σ total latency of completed tasks, per
world and policy. Also reported: the share of awards with a better busy
drone, the mean saving given one, routine vs urgent awards, and wait vs
service time.

`C` is a *one-swap estimate*, not a strict bound. It ignores that the freed
winner could do other work (a further gain) and that the busy drone's later
work is delayed (a cost). The campaign measures the net, and the gate decides
whether the campaign is worth running:

- **max over cells `C` ≥ 10%**: build, then the full campaign (§8).
- **3% ≤ `C` < 10%**: build. The campaign shrinks to the cost check and the
  `firm` arm, and the cut is reported, not tested.
- **`C` < 3% everywhere**: record the finding: *bundles cannot beat
  on-release greedy here, because a busy drone is almost never the earlier
  arrival.* That answers "why not CBBA?" as Finding 34 answered "why not
  optimal?". Building it anyway (for the demo or the paper's method section)
  is your call.

Check: the hook only reads, but it calls A*, which warms the planner's memo.
Every run's summary must match its reference run exactly. A mismatch voids
the gate.

**Outcome (2026-10-20, Finding 39).** All 35 runs reproduced their
references exactly. `C` = 10.7% (`nearest`, nominal and energy_scarce) and
10.1% (`urgency+preempt`, anomaly_scarce), against 3.4–3.6% in
anomaly_sparse and 1.7–1.8% in `anomaly`. The prior in Context was wrong
about *where*. The backlog in the saturated worlds is not where bundles
help, because the drone that frees up is already the nearest. The room is
in the unsaturated worlds, where greedy sends a far idle drone at once
instead of a nearby busy one finishing soon. Urgent work gains ≤ 0.7%. Max
`C` clears the 10% bar narrowly, with per-seed values from 8.4% to 13.6%, so
the full campaign runs.

### 8. Experiment and pre-registered hypotheses

Revised after the gate. 20 seeds, 4000 ticks, comms off, trust off. Arms:
greedy, `+cbba` (replan, L = 3) and `+cbba` firm (L = 3).

| World | Why | Policies |
|---|---|---|
| nominal | largest `C` (10.7%) | `nearest`, `urgency+preempt` |
| energy_scarce | `C` 10.7%, and where a bundle floor defect would show | `nearest`, `urgency+preempt` |
| anomaly_scarce | `C` 10.1%, with urgent work, for H3 | `nearest`, `urgency+preempt` |
| anomaly | `C` ≈ 2%: the control the gate predicts null | `nearest`, `urgency+preempt` |

anomaly_sparse (`C` ≈ 3.5%) is dropped, since it lies between the bars and
adds no test. The L sweep {2, 3, 5} (replan, `nearest`) runs on nominal.
Greedy arms are reused from `baselines_v4/` and `commitment_v2/` if they
re-run bit-identically, and run fresh where no reference exists. About 400
new runs.

Pre-registered (2026-10-20, after the gate, before any build or campaign
run):

- **H1, bundles pay where the gate says (headline):** in nominal, `+cbba`
  replan cuts `nearest`'s mean latency vs greedy by **≥ 5%** (0.5 × `C`,
  ADR 0016's 0.6 margin rounded down for a one-swap estimate rather than an
  event count), p < 0.05 (paired Wilcoxon).
- **H2, and only there (control):** in `anomaly` the latency change is
  **< 3%** either way for both policies. A larger change in either
  direction means the gate's mechanism is wrong.
- **H3, cost:** completion within **1 point** and groundings **not up** in
  every cell (energy_scarce included). Weighted anomaly response not worse
  than greedy by more than **5%** (anomaly, anomaly_scarce).
- **H4, commitment (claim #1 tie-in):** in anomaly_scarce, `urgency+preempt`
  with `firm` tails has a worse weighted anomaly response than with `replan`,
  p < 0.05. Holding tails is more commitment, and Findings 16, 18 and 35
  predict that it costs urgent work.
- **Reported:** C ≈ realised gain per world (how good the one-swap estimate
  was), bundle length distribution, tail churn per tick (replan), messages,
  tails released by preemption, and the L sweep.

## Alternatives rejected

- **Message-passing CBBA (explicit consensus rounds).** Under instant
  in-component comms it gives the SGA result exactly, for several hundred
  more lines. It differs only under message delay, which this sim does not
  model (comms are a component graph per tick). This is a stated limitation,
  not a hidden one.
- **Best-position insertion.** More tour quality per bundle at a multiple of
  the A* calls. If append shows a gain, insertion is the follow-up.
- **Time-discounted reward (λ^t), as in the CBBA paper.** `lead_cells` is
  the same idea in the policies' own units (cells), so no policy needs a new
  discount parameter and `nearest` stays "earliest arrival".
- **Bundles over the optimal resolver.** Finding 34: no matching to optimise.
- **Firm tails as the default.** That would make the default the
  most-committed setting, which claim #1's evidence argues against. It is
  kept as an arm.

## Consequences

- **`BidContext.lead_cells`** is the one change to the policy seam (ADR 0003).
  It defaults to 0, so learned policies and every recorded bid are unchanged.
- **Schema:** none needed. `DroneFrame.bundle` already exists in `schema.py`
  and `types.ts`. Drawing the planned tail on the map is optional
  dashboard work (yours).
- Touches `config.py` (`bundle_max`, `bundle_commit`), `bidding/policy.py`,
  `bidding/fixed.py`, `bidding/auction.py` (the SGA resolver), `sim.py`
  (participants, projected end state, tail promotion, whole-bundle release),
  and tests. About 350–450 lines, plus the gate script.
- **Expected defect to check first:** the projected battery. If tail energy
  is undercounted, drones will be recalled mid-bundle, and groundings or
  forced returns will rise. That is a defect to fix, not a result (the
  Findings 12/19/29 pattern).
- `auction.py`'s module docstring and ADR 0001's naming note ("nothing may
  imply CBBA exists") are updated when this lands.

## Decisions and why

Ekansh delegated these on 2026-10-20, as with ADRs 0014 and 0016. Each was
taken as recommended below.

1. **Tail default: `replan`** (recommended), with `firm` as an arm. The
   alternative is CBBA's literal standing-bid rule: a tail holds until a
   higher bid arrives, then it and everything after it are released. Under
   instant comms and a per-tick re-auction that behaves almost like
   `replan`, for more code.
2. **Gate thresholds: 10% / 3%** on `C`. They are lower than ADR 0016's
   40% / 15% because `C` is a share of all latency, not of an event count.
   At a ~95-tick mean latency, 3% is ~3 ticks a task, about the run-to-run
   noise Finding 34 saw.
3. **`bundle_max` = 3.** Long enough to plan around one busy drone's next two
   jobs, short enough that a stale tail costs little. The sweep checks it.
4. **Go-ahead for the gate run** (35 runs, 8 workers, ~5–10 min at current
   speed).

## Implementation notes (2026-10-20)

Choices made while building it that the sections above did not settle:

- **Two resolver names, no `bundle_commit` field.** `auction.resolver` is
  `cbba` (replanned tails) or `cbba_firm`, so `+cbba` and `+cbba_firm` work as
  spec parts like `+optimal`, with no harness change. `auction.bundle_max`
  (default 3) is the only new config field.
- **One pricing path.** `Simulation._price` runs floor → planner → policy for
  every bid, greedy's included: `_auction_round` was refactored onto it. A
  free drone's bid is the old one exactly (`lead_cells` 0.0 and `committed`
  0.0 add nothing), checked on `anomaly` seed 1 against `baselines_v4/` and
  `commitment_v2/`, and `bundle_max = 1` reproduces greedy (tested).
- **The floor judges the drone now, the policy sees it projected.**
  `check()` reads the current battery and wind. `check_sortie()` reads the
  current battery against everything committed plus the new leg. The policy's
  `Observation` has `self_pos`, `self_battery` and `self_bundle_size` moved to
  the bundle's end.
- **Remaining route is horizontal and ignores reservation hovers**
  (`drone.remaining_flight`), so a busy drone's lead is slightly early with
  altitude or reservations on. Bundles are evaluated flat.
- **`assigned_tick` is set when a drone sets off,** at its first award or at
  promotion, not when a task joins a tail. Wait time keeps its greedy meaning
  ("until a drone started towards it"), and a replanned tail re-awarded every
  tick does not reset it.
- **Preemption can take an urgent task out of a replanned tail** (it is a
  plan), with everything after it. A firm tail is a promise, so preemption
  does not see it. That difference is part of what H4 measures.
- **A free drone whose first award does not take** (the reserve, or no route)
  gets none of its later awards that round. They were priced from its first
  task, so they stay open for the next tick.
- **Comms are refused** (`ValueError`), as the ADR allows. Tails out of
  ground contact would need ADR 0013's sync extended to whole bundles.
- **Counters:** `bundle_appends` (with replanned tails, every tick's re-award
  counts, so it measures churn) and `bundle_promotions` (a drone starting its
  next bundle task with no auction between). Both are in the summary.
- **Seed-1 smoke and diagnostic runs (disclosed).** Run during the build, and
  seen before the campaign, so they are disclosed in the finding. In nominal
  and anomaly_scarce, bundles cut distance ~30–40% and halve recharges, about
  twice the gate's one-swap C. That is the compounding the gate could not see.
  Drone-state shares show no stranded or grounded drone. In `anomaly`,
  `cbba_firm` collapsed (latency 95 → 170, inspections done −20%), consistent with
  firm tails committing each new task before the backlog offers a better
  drone. Hypotheses were not changed.
