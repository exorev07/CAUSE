# 0020 — Re-auction under range-limited comms

**Status:** accepted 2026-11-07 (roadmap item 17) · gate passed the same day (§6) · campaign done the same day (Finding 46: H8a–H8c pass; H8d fails on the known moving → idle shift, not a defect) · **Date:** 2026-11-07 · **Extends:** ADR 0013 (comms) and ADR 0019 §A (re-auction) · **Strengthens:** claim #1

## Context

Claim 1 (Findings 43–45) says the best commitment rule is two-sided:
re-auction routine work after every completion and preempt for urgent work
(`preempt_reauction`). Every run behind it had full comms, because ADR 0019
made `reauction`, `opportunism` and `preempt_reauction` refuse range-limited
comms (`_GROUND_ONLY_COMMITMENT`). Only `preempt` has been tested under comms
(Finding 30), and its gain *grew* as comms degraded. Without this item the
claim has to be cut to "with full comms".

A re-auction under comms raises three questions ADR 0013 does not settle:

1. **Who learns of a completion?** With full comms, one completion reopens every
   unstarted assignment in the fleet. Out of contact, a drone cannot react to a
   completion it never heard of.
2. **What happens to a task released out of ground contact?** Ground's ledger
   still shows the old holder. If another drone wins it, ground will see two
   claims.
3. **What if a drone drops out of contact mid re-auction?**

## Decision

### 1. A completion is heard by the finishing drone's component

The trigger is a **physical completion**: a drone finishes an inspection and is
free. At step 2b2 of the next tick, on that tick's topology (step 2a), every
component that holds a drone freed since the last re-auction step re-auctions.
The others do not. The finished drone is the news: it is new supply, and the
point of a re-auction is to let it take work from a drone farther away (Finding
43's mechanism).

With full comms there is one component and every completion is physical and
reported in the same tick, so this is today's rule exactly. A late report
reaching ground (ADR 0013 §5) does **not** trigger one: it frees no drone.

### 2. What reopens

Every unstarted assignment held by a `MOVING` drone in a triggered component, as
in ADR 0019 (work under way is never dropped):

- **In the ground component**, unchanged: ground's ledger reopens the task.
- **Out of ground contact**, the task goes back into the component's open set
  only (`_comp_open`, which every member's view shares). Ground's ledger is not
  touched; it learns at a sync, as for any other out-of-contact event.

The component's auction then runs as usual (ADR 0013 §3). A drone that wins its
own task back changes nothing, as with full comms.

### 3. A handover out of contact is not a conflict

If another member wins a task released out of contact, its claim carries the
drones it took over from (a chain if it changes hands again). At sync, ground
accepts it over a holder in that list without a conflict: the holder gave the
task up, and the new claimant knows that, because it was in the same auction.
Without this, the handover would look like ADR 0013 §4's conflict, the old
claim's bid could win, and the new holder would drop work for nothing. If the
old holder syncs first, ground already reopens the task (ADR 0013 "Released
claims"), and the new claim is simply accepted.

A task released and won by nobody stays open in the component and reopens at
ground when the old holder syncs, by the existing rule.

### 4. Dropping out of contact mid re-auction cannot happen

A re-auction is atomic within a tick. The topology is fixed at step 2a; release
(2b2), auction (3) and settlement (3a) all run on it. A drone outside the
component never hears the completion and keeps its task. A drone that leaves
contact after winning carries its claim like any other award (ADR 0013 §4).

### 5. Scope

- `reauction` and `preempt_reauction` accept comms.
- **`opportunism` still refuses comms.** It is triggered by announcements in
  ground's ledger, and making announcements per component is a separate design.
  It is a baseline in Finding 43, not part of the headline rule.
- Bundles still refuse every re-auctioning mode (ADR 0017).
- Off, or with R = ∞, nothing changes: an unbounded range must reproduce comms
  off bit-identically for both re-auction modes (test), as ADR 0013 requires.

### 6. Gate (scratch, not citable; `data/runs/scratch_reach/`)

Before building: with `urgency+preempt` under comms (already supported), at
every physical completion, the share of unstarted assignments held by drones in
the freed drone's component ("reach"). 2 seeds, 4000 ticks.

**Rule:** if reach is ≥ 95% at R = 40 in both worlds, comms do not bind a
re-auction at any quoted range; build anyway (the claim needs the coverage) but
report the campaign as a formality.

**Result (2026-11-07): comms bind.**

| R | `anomaly` | `anomaly_spare` |
|---|---|---|
| 80 | 96.1% | 97.9% |
| 60 | 76.5% | 83.5% |
| 40 | 29.3% | 41.3% |
| 25 | 13.4% | 11.6% |

At R = 40 a re-auction sees under half of what it would with full comms. Finding
30's ranges {∞, 80, 60, 40, 25} span bound to unbound, so they are kept.

### 7. Campaign and pre-registered hypotheses

`experiments/configs/comms_pr.yaml`: worlds `anomaly` (saturated, where
`preempt` wins) and `anomaly_spare` (slack, where re-auction wins, Finding 43) ×
R ∈ {∞, 80, 60, 40, 25} plus R = 60 with dropout 0.2 × `urgency`,
`urgency+preempt`, `urgency+reauction`, `urgency+preempt_reauction` × 20 seeds,
4000 ticks, relay on, trust off. Full comms is the bare world. Composite and
pairing are ADR 0019's (`prior.composite`, paired by seed, p < 0.05).

The quoted points are R ∈ {80, 60, 40} and R = 60 with dropout ("R ≥ 40").
R = 25 is reported only (Finding 30's breakdown range).

- **H8a.** `preempt_reauction` beats firm `urgency` on the composite at every
  quoted point, in both worlds.
- **H8b.** At R = 60 its composite gain over firm is at least half its
  full-comms gain, in both worlds (Finding 30's H3 bar).
- **H8c.** In `anomaly_spare` it beats `preempt` on the composite at every quoted
  point. In `anomaly` it is not significantly worse than `preempt` at any quoted
  point.
- **H8d.** No drone is grounded in any run, and at every point its drone-state
  shares are within 5 points of firm's. A point that fails is flagged as a
  possible operational defect before it is read.

**Reported, not pass/fail:** whether re-auction's advantage over `preempt` in
`anomaly_spare` shrinks as R falls (reach falls from 98% to 41%, so it should),
set against preemption's gain, which grew (Finding 30); `preempt_reauction` vs
`reauction`; conflicting awards, duplicate inspections and reallocations per task,
since re-auctioning out of contact is a new source of stale claims.

## Alternatives rejected

- **Re-auction the whole fleet on any completion, ignoring comms.** That is a
  central dispatcher again, which is what ADR 0013 exists to remove.
- **Trigger on reports reaching ground.** A report frees no drone, so a
  re-auction then reshuffles the same drones with nothing new to offer.
- **Keep released out-of-contact tasks assigned until the next sync.** Then
  only the ground component could ever re-auction, and the whole gain would
  depend on ground contact, which is a weaker and less honest rule.
- **Make every handover a conflict (no supersede list).** It drops the new
  holder's claim whenever the old bid was higher, wasting the flight for a
  conflict that is not one.

## Consequences

- `_GROUND_ONLY_COMMITMENT` narrows to `opportunism` for comms; bundles still
  refuse all three. ADR 0019's "Comms" bullet is superseded for the two
  re-auction modes.
- `sim.py`: the re-auction trigger becomes a set of freed drones under comms
  (the old flag is kept with comms off, so earlier runs reproduce); out-of-contact
  release; a supersede list per claim, read at sync.
- No schema, frontend or metric changes are needed. The campaign uses the
  existing comms columns.
