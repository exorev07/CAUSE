# 0009 — The learned policy decides idle behaviour, not only bid scores

**Status:** amended by ADR 0010 (idle behaviour demoted to a secondary action) · **Date:** 2026-10-08 · **Amends:** ADR 0005, claim #1

> **2026-10-10:** Findings 10–11 below were inflated by a stranding defect (Finding 12), and no harder world opened the gap (Finding 13). The seam this ADR specifies was built and is kept; its role as the headline claim is not. See ADR 0010.

## Context

ADR 0005 made an "RL bid policy" the first evaluated novelty claim. Before
building the gym environment, a series of experiments (`docs/paper/notes.md`,
Findings 2 and 5–11) tested whether bid scoring leaves anything for a learned
policy to improve:

- **Per-bid scoring has a ceiling near `nearest`.** No hand-crafted score beats
  it in the original scenarios: not the re-tuned battery term, live info value,
  reward-rate scoring or weight sweeps (Finding 7). Drones free up one at a time,
  so most auction rounds have a single bidder, and with task value near-uniform
  the choice reduces to distance. A learned score over the same features faces
  the same ceiling.
- **Value heterogeneity opens a modest gap.** With seeded anomalies (ADR 0008),
  `fixed` answers anomalies 13–15% faster than `nearest`, at a 2.5% routine
  latency cost (Finding 9). Real, but a small trade-off to learn.
- **Idle behaviour has a large, regime-dependent effect.** Sending idle drones
  toward where the next task will appear cuts risk 2.4% when energy is plentiful
  and *costs* 9.4% completion when it is scarce (Finding 10). No fixed rule is
  right in both regimes.
- **Simple gates do not fix it.** Gating on a drone's own battery, or reacting
  to fleet recalls, fails: the battery is spent before any stress is observable
  (Finding 11). The decision needs foresight about the fleet's energy budget.
  That is a sequential decision, which is what RL is for.

## Decision

**Claim #1 becomes: a learned policy for fleet behaviour, primarily what idle
drones do, secondarily how bids are weighted.** Claim #2 (trust-aware bidding)
is unchanged.

### Primary: `IdlePolicy`, a new seam next to `BidPolicy`

- **When it runs:** for each drone that is IDLE with no task, when it becomes
  idle and every K ticks after (K ≈ 25, as in the prototype).
- **Action:** one of a small discrete set of *options*, each executed by the
  simulation, not by the policy:
  - `HOLD`: stay put (today's behaviour; every existing result uses it)
  - `ANTICIPATE`: fly toward the asset expected to need inspection soonest,
    net of travel time, with no two drones sent to the same asset
  - `COVER`: fly to the rate-weighted centroid of the drone's own share of the
    map (the assets closer to it than to any other drone)
  - `RECHARGE`: return to base and top up early
  
  Choosing among options rather than raw coordinates keeps the action space
  small, which suits PPO's sample budget on a laptop, and keeps every action
  interpretable for the dashboard and the paper.
- **Observation:** the existing `Observation` plus fleet energy context (mean
  and minimum battery, number charging, time since last recall, recent drain
  rate). The drain rate matters: it lets the policy *infer* the energy regime
  rather than be told it.
- **Safety:** unchanged in kind. The simulation refuses any repositioning that
  would take a drone within a margin of the return threshold, before the policy
  is consulted, exactly as the bid floor does. Idle drones stay biddable while
  repositioning, so an option never blocks real work.
- **Determinism:** inference is deterministic, as `BidPolicy` requires (ADR
  0007). Exploration noise exists only inside the training environment.
- **Multi-agent structure:** one policy with shared parameters, applied to each
  drone using its own observation. It is trained on joint experience and runs
  per drone, the standard pattern for homogeneous fleets.

### Secondary, only if time allows: learned bid weights

A `Box(4)` action setting the `BidWeights` of the fixed formula, trained on the
`anomaly` scenario. Target: `fixed`'s anomaly speed without its routine cost
(Finding 9). Dropped first if the schedule slips.

### Training and evaluation

- **Train on a mix of regimes,** with energy and load parameters randomised per
  episode (drain, charge rate, asset count, anomaly rate) over ranges spanning
  `nominal`, `stress`, `energy_scarce` and `anomaly`. A policy trained on one
  regime has no reason to learn the context.
- **Evaluate on held-out parameter values** as well as the named scenarios, so
  the result is about generalisation, not memorisation.
- **Primary metric: time-averaged risk exposure,** criticality × uncertainty
  averaged over assets and ticks. Task latency is misleading here: a drone
  already parked at an asset makes that task's latency near zero by
  construction (Finding 10). Risk must be added to `summarise()` first; today it
  is only computed in scratch scripts.

### Baselines the learned policy must beat

| Idle baseline | What it shows |
|---|---|
| `hold` | today's behaviour; the reference |
| `anticipate` (always) | the best fixed rule with spare energy, the worst when energy is scarce |
| **energy-budget rule** | **the strong baseline**: estimates the sustainable energy surplus from known drain and charge rates and repositions only within it |

The energy-budget rule is the one a reviewer will propose. Success means beating
it on mixed-regime risk. Matching it narrows the claim to "learns the energy
budget from experience instead of being given the energy model", which is still
defensible but has to be stated as such.

## Consequences

- The paper's first contribution is reworded from "RL bid policy" to a learned
  policy for idle behaviour and bidding. The negative per-bid result (Finding
  7) becomes motivation rather than something to hide.
- The `BidPolicy` seam and its safety guarantees are untouched. `IdlePolicy` is
  additive: with `HOLD` as the default, every existing scenario and recorded run
  is unchanged.
- **Fallback if PPO fails to beat the energy-budget rule:** report the regime
  analysis (Findings 10–11) and the engineered rule as the contribution, with the
  learned policy as a matched-performance result. Decide this by early November,
  not at writing time.
- Work order: `IdlePolicy` seam + `HOLD`/`ANTICIPATE` + risk metric → energy-
  budget baseline → gym environment → PPO. PPO runs are overnight jobs; they
  should start in the second half of October.

## Alternatives rejected

- **Per-bid scoring only (the original claim).** Finding 7 shows a ceiling near
  `nearest`; a learned version would probably tie it, leaving no claim.
- **Raw target coordinates as the action.** A 200×200 continuous target space
  needs far more samples than a laptop budget allows, and its decisions cannot
  be explained on the dashboard.
- **Independent learners (one policy per drone).** Ten times the parameters for
  a homogeneous fleet, with non-stationarity between learners. Shared parameters
  are simpler and standard.
- **A hand-tuned gate as the final answer.** Tested in Finding 11: per-drone and
  reactive fleet gates both fail. The model-based budget rule is kept as the
  baseline instead.
