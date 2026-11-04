# 0015 — Claim #1: the commitment study is the core; PPO is a bounded check

**Status:** accepted 2026-10-18 (Ekansh chose option C+); **carried out 2026-10-18: PPO matches `energy_switch` (Finding 33), the tuning round unused** · **Date:** 2026-10-18 · **Amends:** ADR 0011 (framing and schedule; its PPO design stands) and so ADR 0005, claim #1

## Context

Claim #1 has been re-scoped three times, each time because a cheap test showed
the planned learner had little to learn. Idle behaviour is worth 2–4%
(ADR 0009, Findings 12–13). Bid scoring is solved by the one-line rule
`urgency(1)` (ADR 0010, Finding 14). Commitment is where the effects are
(ADR 0011, Findings 15–21):

- **Preemption** cuts anomaly response 26–33% under every factor tried
  (Finding 21), at +0–3% routine latency. It is right everywhere, so it is a
  fixed rule, not a learned one.
- **The reserve** is the only regime-dependent choice. After the
  charging-churn fix it is worth ~5% latency when energy is scarce and costs
  4–15% under load (Findings 19–20). `energy_switch`, a hand rule, already
  takes most of that.

That leaves **~3–5% for any learned policy** above `energy_switch`. ADR 0011
planned PPO as claim #1's learned part and gave a fallback: if PPO cannot match
`energy_switch`, report the hand switch, with mid-November as the decision date.
About 5½ weeks remain, and the paper is unwritten.

Three options were weighed on 2026-10-18:

- **A**, full PPO as ADR 0011 planned: 4–6 days, a likely tie inside a 3–5%
  ceiling, delivered late as the headline.
- **C**, the study as the core, with PPO dropped: fastest, but RL disappears
  from a project proposed around it (ADR 0005).
- **C+**, the study as the core, with PPO as one bounded experiment whose
  result is reported whatever it is.

## Decision

**C+.**

### 1. The paper's first contribution is the commitment study

The claim is: *in auction-based UAV inspection fleets, what the fleet commits
to (preemption, reserve) matters far more than how drones score bids.* It rests
on the citable campaigns `baselines_v4/`, `commitment_v2/` and `robustness/`
(Findings 18–21). It also rests on the defect audit: three operational defects
inflated earlier results, and each was caught by a gate or a mechanism check
and then fixed (Findings 12, 19, 29). The audit is reported as a methodological
lesson. Measure the ceiling, and explain a mechanism before trusting its effect.

*Narrowed 2026-11-03.* Comparing commitment strategies is not new: Østergaard,
Matarić and Sukhatme (IROS 2001; *Autonomous Robots* 2003) found opportunistic
reassignment beats sticking to a task and that the best strategy depends on
noise, and Heap and Pagnucco (AAAI 2012) measured a gain from re-auctioning.
Each changed the whole strategy at once. What is new here is holding the bid
function fixed while commitment varies, so the gain can be split between
commitment and scoring, across load, energy and comms regimes. No decision below
changes. Prior work is in `docs/paper/literature-review.md` §1a.

*Updated 2026-11-03 (ADR 0019, Findings 43–44).* With the published
strategies in the same simulator, preemption alone is the best rule only under
saturation. With slack, re-auctioning after every completion wins by ~17–30%.
**Preemption plus re-auctioning** beats firm commitment by 18–23% in every
regime, beats preemption alone everywhere, and beats re-auctioning alone under
load while matching it (within 0.1%) with slack (confirmed on fresh seeds). So contribution 1 is now "commitment
dominates scoring, and the best commitment rule is two-sided", not "urgency-gated
preemption". PPO's question (§2) was posed over reserve × preempt. A rule that
wins in every regime leaves no regime switch to learn, which agrees with Finding
33's null result.

### 2. PPO answers one bounded question

*Can a learned commitment policy recover the remaining headroom, without being
told the regime?* The ceiling (Findings 18–20) bounds the answer in advance at
~3–5% over `energy_switch`. That bound is stated in the paper before the
result.

The design is ADR 0011's, unchanged:

- **Action:** reserve ∈ {0, 1, 2} × preempt ∈ {on, off}, every
  `decision_every` (25) ticks.
- **Observation:** the `CommitmentContext` signals.
- **Training:** regimes randomised per episode (load, fleet size, energy,
  anomaly rate).
- **Reward:** negative criticality-weighted anomaly response plus a
  routine-latency term, with the weight stated in the paper.
- **Evaluation:** held-out parameters and the named `anomaly_*` scenarios, 20
  seeds, paired tests against `energy_switch`, `preempt` and the best fixed
  setting per regime.

Keeping preempt in the action space is deliberate. A policy that does not
learn "preempt on" is broken, and that is a free sanity check.

### 3. The time box

**Three working days, starting 2026-10-19, hard stop at end of 2026-10-21.**

| Day | Work |
|---|---|
| 1 | Gym env over the `CommitmentPolicy` seam; a random-policy smoke test; first training run overnight |
| 2 | Evaluate; at most one round of reward or hyperparameter changes, logged in the paper notes |
| 3 | 20-seed evaluation campaign; the finding written up |

Whatever exists at the stop is what gets reported. There is no fourth day for
"one more tweak". Every change is logged, so the paper can state how much
tuning the learned policy got.

### 4. How each outcome is reported

| Outcome | Reported as |
|---|---|
| Beats `energy_switch` on the mixed-regime average (p < 0.05) | The learned policy finds headroom the hand rule misses. Size stated against the ceiling. |
| Matches it (no significant difference) | **The expected case.** Learning recovers the hand rule without the energy model: evidence that `energy_switch` is near-optimal. ADR 0011's honest fallback. |
| Loses to it | Reported plainly, with the training budget. It supports the study's framing: the effects are structural, not learnable fine-tuning. |

None of the three outcomes changes contribution 1, which is the point of C+.

### 5. Run in parallel

- **20-seed reruns** of every cell the paper quotes (still open from ADR 0013
  and others), as one campaign on the agreed 4 workers. It is not run at the
  same time as PPO training, which needs the CPU too.
- **A paper skeleton**, mapping each claim to its findings, campaigns and
  figures, so writing can start before the PPO result lands.

## Alternatives rejected

- **A (full PPO as the headline).** It spends the most time on the outcome
  least likely to carry a paper, and lands it late.
- **C (no PPO).** Defensible on the evidence. But RL is a locked scope
  commitment (ADR 0005) and part of the project as proposed, and a bounded
  check keeps it honestly at two to three days.
- **Learning preemption alone.** It is right everywhere (Finding 21), so
  learning it only rediscovers a fixed rule. It stays in the action space only
  as a sanity check.

## Consequences

- ADR 0011's training section stands. Its "decide by mid-November" fallback
  is replaced by §3's time box and §4's reporting table.
- The RL extra (`gymnasium`, `stable-baselines3`, `torch`, already in
  `pyproject.toml` as an optional group) gets installed. It stays optional, so
  the sim and the test suite never need torch.
- New code lives outside the core package's hot path: a gym wrapper over the
  existing seam, a trained `CommitmentPolicy` that loads weights, and a
  campaign config. No change to invariants 3–5: the trained policy must be
  deterministic at decision time (greedy action, no sampling).
- Step 7 resumes. Step 9 (campaign + paper) begins in parallel.
