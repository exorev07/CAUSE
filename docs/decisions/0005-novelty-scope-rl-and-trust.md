# 0005 — Evaluate two novelty claims: RL bid policy and trust-aware bidding

**Status:** accepted, claim #1 amended by ADRs 0009, 0010, 0011 and 0015 · **Date:** 2026-10-02

## Context

`Initial-Plan.md` lists five candidate contributions (RL bid policy, path-planning
depth, active-sensing reframing, region-select/bundle auction, trust-aware
bidding) and names the choice among them as "the biggest open item".

One developer, roughly eight weeks to semester end, plus a conference paper
afterwards. Five rigorously evaluated contributions is not achievable; attempting
it yields five shallow ones and no defensible claim.

## Decision

**Rigorously evaluated** (experiments, ablations, dedicated paper sections):

1. **RL bid policy** — the stated core contribution. *Amended 2026-10-08 by
   ADR 0009: a learned policy for idle behaviour (primary) and bid weights
   (secondary), after per-bid scoring was shown to have a ceiling near
   nearest-task. Amended again 2026-10-10 by ADR 0010: a learned bidding
   policy for the urgent-vs-routine trade-off, gated on measured headroom;
   idle behaviour secondary. Amended a third time 2026-10-11 by ADR 0011:
   a learned commitment policy (reserve and preemption), after the gate and
   ceiling tests found bid scoring exhausted.*
2. **Trust-aware bidding** for *drone* maintenance — the gap the project's own
   literature search found unoccupied (existing work targets maintenance of the
   *inspected asset*, not the inspecting drone). Fault injection yields a clean
   ablation table. *Narrowed 2026-11-03: a later search found drone health
   already used in multi-UAV assignment (Medeiros et al., IEEE SysCon 2014),
   where health is observable from onboard prognostics. The claim is a
   **latent** sensing fault that the drone cannot see in itself, inferred
   from cross-checked inspection verdicts and acted on by servicing
   (`docs/paper/literature-review.md` §6).*

**Implemented and described, not separately evaluated:** active-sensing
info-value framing (it drives task generation, so it is load-bearing regardless).

**Implemented as classical components, not claimed as novel:** bundle auction,
2.5D altitude, A* path planning.

**Deferred, likely Future Work:** the two-tier coarse/fine grid-knowledge split —
roughly two weeks for a distinction invisible on the dashboard.

## Consequences

- The paper gets one learned contribution and one novel-formulation contribution,
  which is a coherent pairing for a conference submission.
- Active-sensing still appears in the paper as the task-generation mechanism; it
  simply does not get its own experiment matrix.
- Reopening this requires a superseding ADR, not an informal change of mind.
