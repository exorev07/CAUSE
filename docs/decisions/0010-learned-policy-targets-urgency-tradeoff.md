# 0010 — The learned policy targets the urgency trade-off, gated on measured headroom

**Status:** amended by ADR 0011 (the gate found the headroom in commitment, not scoring) · **Date:** 2026-10-10 · **Amends:** ADR 0009 (and so ADR 0005, claim #1)

## Context

ADR 0009 made idle behaviour the learned policy's primary action, on the
evidence of Findings 10–11: repositioning idle drones cut risk with spare energy
and cost 9.4% completion when energy was scarce. Two things changed that
(`docs/paper/notes.md`, Findings 12–13):

- **Most of the energy-scarce harm was a simulation defect.** Drones were
  stranded just above the return threshold, too low to bid and too high to be
  recalled. With that fixed (Finding 12), anticipation is −3.6% risk in
  `nominal` and +1.7% in `energy_scarce`. The regime flip is real but small.
- **No harder world opens the gap.** Cyclic load, tighter energy and clustered
  assets keep the idle decision under ~4% risk, and load-cycle-aware timing
  oracles do not beat the fixed rules (Finding 13). There is little left for a
  learned idle policy to find.

The one large gap left between simple policies is on urgent work. In the
`anomaly` scenario, value-aware bidding (`fixed`) answers anomalies 13–15%
faster than `nearest`, at a 2.5% routine-latency cost (Finding 9).

ADR 0009 also taught a process lesson: its rationale rested on a scratch effect
that a defect had inflated, and a design was built on it before that was
caught. This ADR therefore gates the expensive work on a cheap headroom test.

## Decision

**Claim #1 becomes: a learned bidding policy that answers urgent work as fast
as value-aware bidding without its cost to routine work, adapting the trade-off
to fleet load.** Idle behaviour (ADR 0009) stays as a secondary action: the
`IdlePolicy` seam, `HOLD` and `ANTICIPATE` are kept, and a learned policy may
also choose between them, but it is no longer the headline. Claim #2 (trust) is
unchanged.

### Step 1, before any gym or PPO work: the headroom gate

A scratch test of strong hand rules, on the `anomaly` world and variants with
anomalies added to `nominal`, `sparse_fleet` and `energy_scarce`:

- **`urgency(w)`:** `nearest` plus `w · max(0, info_value − threshold)`. It
  bids by distance on routine work and prices only *excess* value, which is
  exactly what an anomaly creates. Swept over `w`.
- `nearest` and `fixed` as references.

Outcomes, decided in advance:

| Result | Meaning | Then |
|---|---|---|
| One `w` dominates `fixed` *and* `nearest` in every world | The trade-off is solved by a hand rule; nothing to learn | That rule becomes the strong baseline; claim #1 falls back to framing (option C) |
| The best `w` differs by world (load) | The trade-off needs context | Proceed: a learned policy that adapts to load is the claim, `urgency` with the best single `w` is the baseline to beat |
| No `w` beats `fixed` on anomalies without the routine cost | The trade-off is hard | Proceed, with `fixed` and the best `urgency(w)` as baselines |

### Step 2, only if the gate passes: the learned policy

- **Action:** a small learned correction to the bid, over the same features the
  fixed formula uses plus load context (open tasks, idle drones, recent anomaly
  rate). Deterministic at inference; the safety floor still runs first. Bid
  components stay populated, so the dashboard can still explain each bid.
- **Objective:** criticality-weighted anomaly response and routine latency,
  reported as a Pareto pair; the training reward is a weighted sum, with the
  weight stated in the paper.
- **Training:** PPO with parameters shared across drones, regimes randomised per
  episode (load, energy, anomaly rate), as ADR 0009 already specified.
- **Evaluation:** held-out parameter values plus the named scenarios, 20 seeds,
  paired tests, against `nearest`, `fixed` and the best `urgency(w)`.

## Consequences

- The `IdlePolicy` seam, `HOLD`/`ANTICIPATE` and the risk metric (built for ADR
  0009) stay: they cost nothing at `HOLD` and give the learned policy a
  secondary action. The energy-budget idle baseline is dropped; with only
  ~2–4% at stake it is not worth building.
- Risk exposure stays a reported metric, but it is not the primary objective:
  in `anomaly`, `fixed` answers spikes faster yet has marginally *higher* mean
  risk than `nearest` (Finding 9), so risk alone cannot see the trade-off this
  claim is about.
- ADR 0008's known gap matters more now: a spike on an asset that already has
  an open task does not raise that task's bid value. The learned policy's
  observation should include live value; revisit when building the features.
- **Fallback, decided now:** if the gate shows a single hand rule solves the
  trade-off everywhere, the paper's contribution is the safety-structured
  learning seams plus the empirical study of where learning does and does not
  help in auction fleets (Findings 7–13). Decide by the end of October.

## Alternatives rejected

- **Keep idle behaviour primary (ADR 0009 as written).** A 2–4% effect at best
  (Findings 12–13) is too thin to headline.
- **Go straight to PPO on bid weights.** Repeats ADR 0009's mistake: building
  before measuring whether a hand rule already captures the gap.
- **Per-bid scoring on the original scenarios.** Ties `nearest` (Finding 7);
  value only carries signal once anomalies make it heterogeneous.
