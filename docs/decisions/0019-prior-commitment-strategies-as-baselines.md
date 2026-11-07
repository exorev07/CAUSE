# 0019 — Prior commitment strategies as baselines, a task-value spread sweep, and the scoring × commitment factorial

**Status:** accepted 2026-11-03, built the same day · **Date:** 2026-11-03 · **Strengthens:** claim #1 (ADRs 0011, 0015) · **Motivated by:** literature review §1a (fourth pass)

## Context

The fourth literature pass (review §1a, ADR 0015 "Narrowed 2026-11-03") found
that comparing commitment strategies is not new. Østergaard, Matarić and
Sukhatme (2001, 2003) found that opportunistic reassignment beats sticking to a
task and that the best strategy depends on noise. Heap and Pagnucco (2012)
measured a gain from re-auctioning unstarted tasks after every completion.
Schneider et al. (2015) found that auction design matters less once tasks arrive
online. What is still ours is holding the bid function fixed while commitment
varies. A reviewer will raise three objections that the current campaigns do not answer:

1. **"You never compare against the published strategies."** Every commitment
   baseline is ours (`preempt`, `preempt_reserve`, `energy_switch`). The prior
   strategies were each tested in their own simulator, on their own metric.
2. **"Scoring ties `nearest` by construction."** A task is generated when an
   asset's info value (criticality × uncertainty) crosses
   `generation_threshold` (0.35), so every auto task is born at about the same
   value. With equal values, every bid formula reduces to distance (CLAUDE.md
   gotcha; Findings 5–11). `anomaly` breaks the tie for urgent work only.
3. **"How much is commitment, how much is scoring?"** The claim is a
   decomposition, but no campaign crosses the two. `commitment_v2/` has
   `nearest`, `urgency` and `urgency+preempt`, never `nearest+preempt`.

Each takes a small policy or config change and one campaign. Together they turn
"we propose urgency-gated preemption" into "we place the existing strategies on
one commitment spectrum, in one simulator, with the bid function held fixed".

## Decision

### A. Two prior strategies as `CommitmentPolicy` modes

The spectrum, ordered by what triggers decommitment from a routine task a
drone is flying to (status `ASSIGNED`, drone `MOVING`; work already
`IN_PROGRESS` is never dropped, in any mode):

| Mode | Decommits when | Prior work | In CAUSE |
|---|---|---|---|
| firm | never | Contract Net (Smith 1980) | exists: no commitment policy |
| **preempt** | an urgent task nobody idle took | Doucette et al. 2016; ours (ADR 0011) | exists |
| **opportunism** (new) | an open task bids better than the current one by margin *m* | Østergaard et al. 2001 | new |
| **reauction** (new) | any task completes: every unstarted assignment reopens | Nanjanath & Gini 2010; Heap & Pagnucco 2012 | new |
| replanned bundle | each round, the bundle tail is re-bid | Buckman et al. 2019; CBBA | exists: `+cbba` vs `+cbba_firm` (ADR 0017) |

- **`reauction`.** When any task reaches `DONE`, then at the next tick (step
  2b2, before reservations) every drone `MOVING` to an `ASSIGNED` task releases
  it (task back to `OPEN`, drone `IDLE` where it is). The auction re-prices
  everything with the same `BidPolicy`. A drone that wins its own task back
  keeps its original claim and assignment ticks, so a no-op re-auction changes
  no latency metric. No urgency test: that is the point of the baseline.
  It costs about 9× the runtime of a firm fleet in the saturated world. That is
  the strategy's real cost (Schneider et al. 2014 make the same point about bid
  counts), so it is kept.
- **`opportunism(m)`.** Announcement-triggered, after preemption (step 3b2).
  A task that became open since the last step (new and not taken by an idle
  drone, or reopened) is offered to every drone flying to routine work. Each
  prices it through its `BidPolicy` and re-prices its current task from where
  it is now. If the new task beats the current one by more than *m* (relative
  to the current bid's size), the drone abandons and is assigned the new task.
  Offers are granted largest gain first, one per drone and per task. The sortie
  floor is checked first, as for a bid. *m* is the hysteresis every switching
  rule needs (review §2 row 15). Default *m* = 0.2
  (`commitment.switch_margin`). The gate (§E) tries {0.1, 0.2, 0.5}, and the
  campaign uses the best of them on the composite score, so the baseline is
  not a straw man.
  *Built 2026-11-03:* the first version re-priced every open task every tick,
  which ran 30× slower than a firm fleet. The announcement trigger runs about
  2× slower and made the same number of switches on the test world (28 vs 28
  in 600 ticks). It is also closer to the original: Østergaard's robots
  reacted to new emergencies.
- **Representation.** `Commitment` gains `reauction: bool = False` and
  `switch_margin: float | None = None`. Both are off by default, so every
  earlier result is unchanged. They combine with `reserve` as `preempt` does.
  New policies: `ReauctionPolicy` (`reauction`) and `OpportunismPolicy`
  (`opportunism`).
- **Invariants.** Bids only through `BidPolicy` (3); sortie floor before the
  switch (4); no randomness at decision time (5); `components` populated on
  every award, with `{"reauction": 1.0}` or `{"switched": margin}` (6).
- **Comms.** Both modes refuse range-limited comms in this ADR, as `+cbba` does.
  Commitment under comms is Finding 30's question, and it is already answered for `preempt`.
  *Superseded for `reauction` and `preempt_reauction` by ADR 0020 (2026-11-07):
  they re-auction per comms component. `opportunism` still refuses.*

### B. Task-value spread

A knob that spreads task value at birth without changing mean load:
`tasks.threshold_spread` = *w*. Each asset draws its own generation threshold
once, uniformly from [*c* − *w*, *c* + *w*], from a stream of its own
(`[seed, 19]`, like the trust and fault streams; 17 is reserved for ADR 0018's zone events). Drawing from the main stream
would also move weather and anomalies, so the spread world would differ in more
than task value. *w* = 0 draws nothing and is today's world. Only task
generation reads the per-asset threshold. `urgency`'s bonus, staging, the shock
button and `analyze.py`'s "taskable" set keep the global 0.35.
A task is then born at roughly its asset's threshold, so values differ by up to 2*w*.

**The centre *c* is load-neutral** (`sim.load_neutral_centre`). An asset
generates tasks at a rate of roughly 1/threshold, so it holds the mean of
1/threshold at 1/0.35: ln((*c* + *w*)/(*c* − *w*))/2*w* = 1/0.35. That gives
*c* = 0.360, 0.387 and 0.432 at *w* = 0.1, 0.2 and 0.3. *Amended 2026-11-03,
after the gate (Finding 42) and before any campaign run:* a range centred on
0.35 raised task count by +14% at *w* = 0.2 and +33% at 0.3, so spread was
confounded with load.

- Sweep *w* ∈ {0, 0.1, 0.2, 0.3}.
- **Load check.** Report tasks generated per run at each *w*. If it moves by
  more than 10% from *w* = 0, that point is confounded with load. On the gate,
  with the load-neutral centre, the change is within ±1.5% (`nominal`) and −4 to
  −6% (`anomaly`) up to *w* = 0.2. At 0.3 it is −7% and −12%: thresholds up to
  0.73 put more low-criticality assets out of reach (Finding 27's effect). So
  H4 is read at *w* = 0.2, and 0.3 is reported with that caveat.
- Disclosed in the paper as a stress test of Findings 5–11, not a new world.

### C. The factorial

Scoring {`nearest`, `urgency`} × commitment {firm, `preempt`}, plus
`fixed` × the same two as a third scoring level. Report, per regime, the share
of the composite-score variance explained by each factor and their interaction
(two-way ANOVA on per-seed scores, seeds as blocks). That gives the abstract one
number in place of a list of Findings.

### D. Metrics

Existing: criticality-weighted anomaly response, routine latency, risk,
completion, energy per task, preemptions. New:

- **`reallocations`** (and `reallocations_per_task`): drones taken off a task
  they were flying to, whether by preemption, a switch, or a re-auction that
  changed the outcome. A re-auction that hands a drone its own task back is not
  counted. This is the churn cost Heap and Pagnucco do not report.
- **`wasted_distance_share`**: cells flown towards tasks later taken away, as a
  share of all distance flown. That denominator includes return trips, since
  task-bound distance is not tracked separately.

### E. Gate (scratch, not citable)

`data/runs/scratch_prior/`, 2 seeds, `anomaly` and `anomaly_scarce`, 4000
ticks. It checks two things:

1. **Mechanism.** `reauction` and `opportunism` both produce nonzero
   `reallocations`, and the event log shows the releases where expected.
2. ***m* choice.** Pick *m* for the campaign.

No hypothesis is tested on the gate.

*Gate run 2026-11-03 (Finding 42):* both modes run and churn, and no drone was
grounded. *m* = 0.2 kept: it had the best composite over `anomaly` and
`anomaly_scarce` (−9.8% vs `urgency`, against −9.6% at 0.5 and −4% at 0.1).
The spread load check led to the load-neutral centre (§B).

### F. Campaign `prior_commitment/` (citable)

`urgency` bidding throughout for part A:

- policies: `urgency`, `urgency+preempt`, `urgency+opportunism`,
  `urgency+reauction`, `urgency+energy_switch`, `nearest+preempt`,
  `fixed+preempt` (the last two complete §C's factorial alongside
  `commitment_v2/`'s `nearest`, `fixed`, `urgency`; rerun those three here so
  every cell shares one code version)
- scenarios: `anomaly`, `anomaly_spare`, `anomaly_sparse`, `anomaly_scarce`
  (as `commitment.yaml`)
- 20 seeds, 4000 ticks: 9 policies × 4 × 20 = 720 runs
  (`experiments/configs/prior_commitment.yaml`). `reauction` runs ~9× a firm
  run in saturated worlds, so expect it to dominate the wall time.

Then campaign `value_spread/` (`experiments/configs/value_spread.yaml`): *w* ∈
{0, 0.1, 0.2, 0.3} × {`nearest`, `fixed`, `urgency`, `urgency+preempt`} ×
{`anomaly`, `nominal`}, 20 seeds, 640 runs.

### G. Hypotheses (pre-registered; paired tests vs `urgency+preempt`, p < 0.05)

- **H1, benefit.** `opportunism` and `reauction` do **not** beat `preempt` on
  criticality-weighted anomaly response in any of the four regimes. Rationale:
  under `urgency` bidding, both modes can also pull a drone to urgent work, but
  only `preempt` targets it.
- **H2, cost.** `opportunism` and `reauction` each cost more than `preempt` on
  `reallocations` (at least 2×) **and** on routine latency or energy per task
  (at least +5%) in at least two of the four regimes.
- **H3, decomposition.** Commitment explains a larger share of composite
  variance than scoring in at least three of the four regimes (§C).
- **H4, spread.** In `anomaly` at *w* = 0.2, the scoring gap stays below half
  the commitment gap on the composite. The composite is the mean of the paired %
  changes in weighted anomaly response and mean latency, as in Finding 33. The
  scoring gap is the better of `fixed` and `urgency` vs `nearest`, all firm. The
  commitment gap is `urgency+preempt` vs `urgency`.
  *Amended 2026-11-03, after the gate and before any campaign run.* The first
  wording used *w* = 0.3, which is confounded with load (§B). It compared the
  gaps on routine latency, where preemption's gain does not show (its gain is
  in anomaly response). And its only scoring rule was `urgency`, which rewards
  only value above the global 0.35. `fixed` weights value directly, so it is
  the fair test of whether scoring can use the spread. `nominal` is reported as
  a control. On the gate, `urgency` and `nearest` are identical there at every
  *w*: with spare capacity, order does not matter.

**Reading the outcomes.** Every outcome is reportable:

- *H1 and H2 pass:* urgency-gated decommitment gets the anomaly benefit of
  weak commitment without its churn. That is the paper's sharpest sentence.
- *H1 fails:* a weaker-commitment strategy wins on anomalies, and the paper says
  so, placing it on the spectrum by regime, as Matarić 2003 did for noise.
- *H4 fails:* scoring does matter once values differ. The paper reports where
  the crossover is, and states claim #1 as holding in the uniform-value regime
  of persistent inspection. This is narrower but still true, and it answers
  objection 2 head-on instead of leaving it to the reviewer.

## Consequences

- Two new commitment modes and one task knob, all off by default. Every earlier
  campaign result is unchanged. A test asserts that `w = 0` reproduces a pinned
  `summarise()` (with `run_id` popped).
- Related work stops being "others proposed mechanisms" and becomes "here is
  where each of them sits". It costs about two days of building plus about 70
  minutes of campaigns.
- The paper gains a decomposition figure (§C) and a value-spread figure (§B).
  Within ICAR's 6 pages, B can go to a single sentence plus a supplementary
  table if needed.

## Alternatives rejected

- **Port each prior system whole** (DEMiR-CF, CHTS-CC, DySOMA). Each bundles
  several mechanisms, which is exactly what review §1a criticises. Taking only
  the commitment rule is the fair comparison.
- **Reproduce Doucette et al.'s interruption-cost model.** It is preemption
  with a learned penalty, which is the `preempt` point plus a dose
  (Finding 35 already sweeps the dose).
- **Spread value by batching task generation** (survey every K ticks). That
  also delays tasks, so it confounds spread with latency.
- **Run the gate's hypotheses on 2 seeds.** No: the gate checks mechanism only.
  Findings 10–11 were inflated by trusting scratch effects.

## Outcome (2026-11-03)

Campaigns `prior_commitment/` (720 runs, then 80 + 320 more) and
`value_spread/` (640). Findings 42 (gate), 43 (H1–H4), 44 (H5, confirmed on
fresh seeds). Readout: `experiments/prior.py`.

- **H1 fails, H2 fails.** Re-auctioning beats preemption by 17% on anomaly
  response in both slack regimes; preemption wins under saturation. Neither
  weaker mode costs latency or energy: churn rises, cost does not.
- **H3 passes (4/4), H4 passes.** Commitment dominates scoring where anything
  matters (75% / 71% of composite variance under load). Spreading task value
  does not let scoring catch up; `fixed` gets worse as values spread.
- **New, H5 (pre-registered after the exploratory run, confirmed on seeds
  21–40):** `preempt_reauction` (both at once) beats firm commitment by 18–23% in
  every regime and preemption alone everywhere; it beats re-auctioning alone
  under load and matches it (within 0.1%) with slack. (Wording corrected
  2026-11-04: "beats each half alone" overstated the slack regimes.)
- **For the paper:** the pre-registered sentence ("preempt gets weak
  commitment's benefit without its churn") is false and is not used. The
  result is better than that: the best rule is two-sided, and within
  the regimes tested no regime switch is needed once the two mechanisms are
  combined (do not generalise this to "the regime-dependence Matarić et al.
  2003 found disappears": their regime axis was sensor noise, not tested here). Claim 1 is restated in Finding 44.
- **For ADR 0015:** a learned regime switch over {reserve, preempt} has nothing
  left to learn here. One fixed rule wins everywhere. Recorded there.

**Addendum (2026-11-07, roadmap item 18, Findings 47–48).** The ordering above assumes a
decommit costs only the flying already done. With a hold of k ticks per decommit
(`commitment.decommit_cost_ticks`), firm commitment wins from k = 20 (`anomaly`) and k = 40
(`anomaly_spare`), about a quarter of a task's latency in both; `preempt_reauction` is the most
fragile, because re-auction reopens the urgent claims preemption just made. A variant that keeps
urgent claims (`preempt_reauction_keep`) ends that churn but costs ~7% when decommits are free and
does not move the crossover. "One fixed rule wins everywhere" holds only for cheap decommits.
