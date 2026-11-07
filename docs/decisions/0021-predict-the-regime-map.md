# 0021 — Predict the regime map from the firm fleet's queueing delay

**Status:** accepted 2026-11-07 (roadmap item 19) · scratch gate read the same day (§2) · campaign done the same day (Finding 49, §6: the sign rule holds, H11a/H11c pass; H11b, H11d, H11e fail) · **Date:** 2026-11-07 · **Extends:** ADR 0019 (commitment strategies) · **Strengthens:** claim #1

## Context

Findings 43–44 measured *where* each one-sided commitment rule wins: urgency-gated
preemption (`preempt`) under saturation, re-auction after every completion (`reauction`)
with slack, and the two-sided `preempt_reauction` matching the better one in each. That is
a map read off a simulator. Item 19 asks whether a load measure says which rule wins
*without* running either of them, which would turn the map into a rule of thumb an operator
can use. If no simple measure does, item 19 is a short negative result.

## 1. Quantities

- **g**: the composite (ADR 0019: mean of the paired % changes in criticality-weighted
  anomaly response and mean latency) of `urgency+preempt` vs `urgency+reauction`, per
  seed, then averaged. g < 0: preemption wins.
- **Predictor, computed from the firm `urgency` run only:** W/S, the mean time a completed
  task waited for an award (`wait_ticks`) over the mean time from award to completion
  (`service_ticks`), each averaged over that point's seeds before the ratio. It needs one
  run of the plain auction, never of either commitment rule.

## 2. Scratch gate (2026-11-07, not citable)

`data/runs/scratch_regime/` (`gate.yaml`, `gate.py`, `posthoc.py`): 15 fresh points on
three axes (fleet 4–20 drones in `anomaly`; assets 80–140 and decay 0.003–0.006 in
`anomaly_spare`), firm / `preempt` / `reauction`, 2 seeds, 4000 ticks, 0 grounded.

- **Pre-stated predictor, busy share U (1 − idle share): passed by the letter, rejected.**
  G1 Spearman(U, g) = −0.76, G2 and G3 one miss. But U saturates at ~0.96 (inspecting and
  charging count as busy). The six fleet points 4–14 drones all lie in U = 0.962–0.964
  while g runs from +22% to −40%, so the threshold decided the sign on the third decimal.
  U separates slack from saturation; it cannot rank inside saturation, which is where the
  sign changes. A pass that rests on that is not used.
- **Post hoc, W/S:** Spearman −0.94, and g changes sign at W/S ≈ 1 with **no miss** at 15
  points (`assets_140`, W/S 0.99, g −2.4%, sits on the line). Offered load ρ = λS/c also
  separates them, but only at ρ ≈ 0.98, the edge of stability, which is not usable.
- **M/M/c (Erlang C) does not predict W/S:** it overestimates it 2–9× and misorders points.
  CAUSE is not an open Poisson queue: an asset with an open task raises no new one, so
  arrivals throttle themselves under load (a finite-source, machine-repair-like system).
  A closed form would have to model that; it is not attempted here (§5).

Because W/S was chosen after the scratch points were seen, those 15 points are not
evidence for it. The citable test below is on points the predictor has never been
computed on, with the threshold fixed in advance.

## 3. Decision

The rule under test: **preempt pays once a task waits longer for a drone than it takes to
serve it (W/S > 1); below that, re-auction pays.** Threshold fixed at **W/S = 1** (the
round number the gate crossed at, not a fitted value).

### Test sets

- **A, blind (fresh):** campaign `regime_map` (`experiments/configs/regime_map.yaml`),
  14 points none of which has been run before: fleet 7/9/11/13/16 in `anomaly`; assets
  90/110/130/150, decay 0.0035/0.0050 and, a new axis, inspection duration 30/40/60 ticks
  in `anomaly_spare`. Firm, `preempt`, `reauction`, `preempt_reauction`, seeds 1–20,
  4000 ticks. A new axis matters because inspection time changes S itself, so it tests
  the normalisation rather than reusing a load knob the gate already saw.
- **B, held-out existing points (outcomes already known, predictor not yet computed):**
  the 10 points of `robustness_pr/` (item 16, seeds 1–20) and the three ADR 0019 regimes
  other than `anomaly` in `prior_commitment/` (seeds 1–20). Their g signs are partly
  known from Findings 44–45, so B is weaker evidence than A and is reported as such.
- **Out of scope:** decommitment cost k > 0 (Finding 47). A firm fleet never decommits,
  so its W/S cannot see k; the rule is stated for cheap decommitment, the same boundary
  Claim 1 already carries. Range-limited comms (Finding 46) are also out of scope:
  re-auction's reach, not load, drives the result there.

### Hypotheses (pre-registered 2026-11-07, before any `regime_map` run)

Paired by seed, p < 0.05, n = 20 per point.

- **H11a** On set A, sign(g) is negative exactly where W/S > 1, at every point where g is
  significant; at most one miss.
- **H11b** On set A, Spearman(W/S, g) ≤ −0.8.
- **H11c** On set B, the same fixed threshold gets the sign of every significant g right,
  at most one miss.
- **H11d** On set A, the two-sided rule beats `reauction` (composite, significant) at every
  point with W/S > 1, and is within 2% of it (mean) at every point with W/S < 0.5. No
  prediction in between.
- **H11e** No drone grounded in any `regime_map` run; drone-state shares of each policy
  within 5 points of firm's at every point, else the point is flagged before reading.

If H11a or H11c fails, the finding is that the regime map is *not* predicted by queueing
delay alone, and the paper reports the measured map without a rule of thumb.

## 4. Consequences

- One readout, `experiments/regime.py`, computes W/S from the firm runs and tests
  H11a–H11e; one figure, g against W/S for sets A and B with the threshold drawn.
- If it holds, the paper's regime sentence becomes operational: a manager who can read
  the plain auction's queue (wait vs service) knows which commitment rule a fleet needs,
  and `preempt_reauction` is the rule that needs no such reading.

## 5. Not done

- A config-only predictor (W/S from asset count, decay rates, fleet size and speed,
  without a firm run). It needs the finite-source queue in §2; kept for the journal
  version with item 21.
- Fitting a threshold. The gate saw the crossing near 1 and the test uses 1; fitting it
  on set A would leave nothing to test it on.

## 6. Result (2026-11-07, Finding 49)

Campaign `data/runs/regime_map/` (1120 runs), readout `experiments/regime.py` →
`data/runs/regime_map/report.md`, figure `regime_map.{png,pdf}`. The hypotheses were
committed as H10a–H10e (`a39b408`) and renamed H11a–H11e afterwards only because
Finding 48 had already used H10; their content is unchanged.

- **H11a passes, H11c passes:** the fixed W = S threshold gets the sign right at all 12
  significant fresh points and all 10 significant held-out points. The five points that
  are not significant sit at W/S 0.97–1.44 (`fleet_11`, `assets_150`, `anomaly_sparse`,
  `spike_low`, `spike_high`): ties near the line, as a threshold rule predicts.
- **H11b fails** (Spearman −0.76): the sign is predicted, the size is not. The whole miss is
  the new inspection-time axis (without it −0.97, post hoc): a longer stay on station makes
  travel a smaller share of each task, so re-auction, which saves travel, gains less at the
  same W/S.
- **H11d fails, in the two-sided rule's favour:** it beats re-auction at every W/S > 1 point,
  but it also beats it by 4–6% (significant) at W/S 0.2–0.5, where a tie was predicted. Its
  edge over re-auction grows smoothly with W/S (Spearman −0.97 on A, −0.87 on B, post hoc);
  the tie of Finding 44 holds only near W/S ≈ 0.1 or below.
- **H11e fails** on the known moving → idle shift at the slack points (re-auction flies
  less; up to 18 points, nothing charging, 0 grounded anywhere), as in Findings 43 and 46.
  Not a defect; the criterion should have excluded that shift.
