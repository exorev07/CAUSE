# 0023 — Cost-aware two-sided commitment: price each decommit's hold where it is chosen

**Status:** accepted 2026-11-11 · scratch gate passed the same day (§3) · campaign
pre-registered in `experiments/configs/decommit_priced.yaml` (H12a–f) and done the same day
(Finding 51, §4: H12a/c/d/f pass; H12b and H12e fail at one point each) · **Date:** 2026-11-11 ·
**Extends:** ADR 0019 (commitment strategies), roadmap item 18 (Findings 47–48) ·
**Strengthens:** claim #1

## Context

Finding 47 put a boundary on Claim 1: with a decommitment cost of k ticks (the drone holds
still after it is taken off a task), every commitment mode loses to firm commitment from
about a quarter of a task's latency (k = 20 saturated, 40 with slack), and the two-sided rule
`preempt_reauction` is the most fragile, because re-auction reopens the urgent claims
preemption has just made (a churn loop). Finding 48 removed the loop
(`preempt_reauction_keep`) but not the boundary, and cost 7% at k = 0. Both modes are
cost-blind: they decide to decommit without looking at what the decommit costs. The best mode
at each k is a different mode (two-sided → preempt or re-auction → firm), so an operator
would have to know k and the regime and pick.

Before building, the obvious alternative was checked on existing data: an oracle that picks
the best existing strategy per benchmark world (suite v1, all k = 0) gains 0.005% on average
(max 0.2%) over `preempt_reauction`. Switching between existing rules has no headroom while
decommits are free; the headroom is all on the cost axis.

## Decision

A new mode, `preempt_reauction_cost` (`Commitment.price_holds = True`), identical to
`preempt_reauction` except that each decommit's hold is charged where the decommit is chosen:

1. **Preemption gate.** Pull drone D (on routine work) for urgent task U only if
   `k + flight(D → U) / speed` is earlier than `_soonest_free(U)`: the soonest any other busy
   drone could finish its current job (remaining hold + flight + inspection) and fly to U.
   Octile distances, so the alternative is optimistic and the gate errs towards not
   preempting.
2. **Re-auction pricing, through `BidContext.lead_cells`** (no new scoring path; invariant 3
   holds): a drone the re-auction released pays k ticks of delay to take any task but its own
   back; a bid on a task released from another drone pays k for the hold that drone would
   take; a held drone pays its remaining hold. The lazy greedy bound stays valid (a lead only
   lowers a route-monotone bid).

At k = 0 every lead is 0, so the auction is exactly the cost-blind one; only the preemption
gate differs. A new mode, never a change to `preempt_reauction` (Findings 43–50 rest on it).
Refuses bundles, as the other re-auction modes do. Comms: allowed, unexamined (not in the
campaign).

## 3. Scratch gate (2026-11-11, not citable)

`data/runs/scratch_cost/` (`gate.yaml`, `gate.py`): Finding 47's 14 worlds, seeds 1–5, paired
with `decommit_cost/`. Stated before the run: G1 k = 0 within +3% of the two-sided rule; G2
beats firm at k = 20 (`anomaly`) and k = 40 (`anomaly_spare`); G3 within +5% of firm at
k ≥ 80. **All three pass:** k = 0 +0.0% in both regimes (in `anomaly` the gate cut
preemptions ~40% at equal composite; in `anomaly_spare` the runs are byte-identical);
vs firm −24.9 / −17.1 / −6.4 / −7.3 / +0.0 / +0.7 / +0.7% (`anomaly`, k = 0…160) and
−17.0 / −15.1 / −14.2 / −7.8 / −2.7 / +3.3 / +2.0% (`anomaly_spare`); completion 0.97–0.98
at every k (cost-blind: 0.50 at k = 160).

## 4. Result (Finding 51, `data/runs/decommit_priced/`)

20 seeds, paired with `decommit_cost/` and `decommit_keep/`. Matches the cost-blind rule at
k = 0 (−0.1% / +0.0%), never above +2.2% vs firm at any k (cost-blind: up to +452%), beats
the cost-blind rule by 51–76% at every k ≥ 40, and is within +2.7% of the best of six
existing modes at 13 of 14 points (it beats all of them at `anomaly_spare` k = 20). Misses:
`anomaly` k = 20 ties firm (−2.2%, n.s.; no existing mode beats firm there); `anomaly_spare`
k = 80 is +3.5%* behind `preempt_reserve`, which never needs to decommit. Reallocations per
task fall to 0 as k grows, so the rule becomes firm commitment by itself.

## Consequences

- If H12 holds, Claim 1's boundary becomes a design result: the cost-blind two-sided rule
  needs cheap decommits, a cost-aware one does not, and one rule told only k follows the best
  mode along the cost axis.
- **Prior art (seventh literature pass, 2026-11-11):** pricing decommitment is established:
  leveled commitment (Sandholm & Lesser 2001), a decommitment fee inside second-price bids
  (Dai, Sycara et al. 2009), UAV swaps and preemption gated on a switching threshold (Ahmed et
  al. 2005; Dou et al. 2025), cooperative agents weighing a decommit's impact on others (Van
  Dyne & Tsatsoulis 2010), and ambulance dispatch rules that preempt only when it saves time.
  The rule is not the contribution. The contribution is the measurement: across a 32x range of
  decommitment cost, the cost-blind two-sided rule falls up to 450% behind firm commitment and
  the cost-aware one never more than ~2%.
- The mode needs k. An operator who does not know k must estimate it; the campaign does not
  test a misestimated k (future work, one sentence).
