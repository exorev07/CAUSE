# 0012 — Trust-aware bidding: latent defects, cross-checked inspections, drone maintenance alerts

**Status:** accepted 2026-10-12, with the primary metric changed after the headroom gate (§7); yes/no reports failed in the campaign (Finding 23); measured-reading gate (§9) passed 4 of 5 thresholds, failed on cost (Finding 24); implemented and campaigned (§10, Finding 25): 3 of 5 at the pre-registered share on 20 seeds, no share passes all five, reported as a disclosed trade-off; targeted cross-checks (§11, follow-up variant): 3 of 5 at the graded 5% base share, an oracle passes 5 of 5 (Finding 36); novelty claim narrowed 2026-11-03 (Context) · **Date:** 2026-10-12 · **Implements:** ADR 0005, claim #2

## Context

Claim #2 (ADR 0005) is trust-aware bidding for *drone* maintenance: a fleet that
notices from its own inspection results that one of its drones has gone
unreliable, avoids relying on it, and tells the manager it needs servicing. The
literature search found work on predictive maintenance of the *inspected asset*,
not of the inspecting drone.

*Narrowed 2026-11-03.* A fuller search found the claim too broad in two ways,
and neither changes any decision below:

- **Drone health in assignment exists** when health is observable: Medeiros et
  al., "PHM-based Multi-UAV task assignment" (IEEE SysCon 2014) assigns tasks
  using each UAV's prognostics. The fault here is **latent**: a degraded sensor
  that the drone cannot detect in itself and that leaves its behaviour
  unchanged, so it has to be inferred from disagreement with peers.
- **Trust from comparing measurements exists** in coverage: Pierson and
  Schwager (ISRR 2013, Springer 2016; IJRR 2017) adapt inter-robot trust online
  from sensor disagreement. What is new here is the inspection setting (discrete
  verdicts, false clears as the harm), the cost of the cross-check share, and
  acting by servicing rather than reweighting or exclusion.

The paper states claim #2 in these terms. Prior work for each point is in
`docs/paper/literature-review.md` §6.

The seams exist and are inert: `Drone.trust` is pinned at 1.0, the `fixed`
formula has a trust term, tasks carry `redundancy_required`, and
`EventKind.MAINTENANCE_ALERT` is never raised. `Initial-Plan.md` sketches an
EWMA score, cross-validation by 2–3 drones with a majority rule, an alert below
70%, and fault injection.

What it never specifies is what a *bad inspection* is. Today every inspection
is perfect: it resets the asset's uncertainty to 0. Trust needs something an
inspection can get wrong, which the simulation does not yet have.

Claim #1 also left a process lesson: three learning targets were chosen on
effect sizes that shrank once their mechanisms were examined (Findings 12–20).
So this ADR fixes the model and the experiment first, and gates the build on a
cheap measurement of how much trust can matter at all.

## Decision

### 1. Ground truth: latent defects

Each asset can carry a hidden **defect** (a crack, a failing insulator) that
only an inspection can find. Defects appear at a seeded rate from the main
simulation stream during the environment step, so every policy faces the same
defects (ADR 0007). A defect does not raise uncertainty by itself; it is
invisible until inspected. The metric is **criticality-weighted defect
exposure**: ticks from a defect appearing to its detection, weighted by the
asset's criticality. Defects never detected count as exposed until the run ends.

Anomaly alerts (ADR 0008) stay as they are: an alert is new information that
something may be wrong. A defect is what is actually wrong.

### 2. Sensing: inspections can miss

An inspection by a healthy drone detects a present defect with high probability
(0.95). A **faulty** drone's sensor has degraded: it detects with a much lower
probability, and it still reports the asset as inspected, so the fleet's belief
says "known" while the defect stays. This "false clear" is the harm trust exists
to prevent.

Detection outcomes are drawn from a **separate sensing stream**, seeded from
the run seed. Which drone inspects which asset depends on the policy, so these
draws cannot come from the main stream without putting each policy in a
different world.

### 3. Fault injection

A configurable number of drones become faulty at seeded times (sensor
degradation, the primary fault). Secondary faults for the ablation, if time
allows: false self-reports (claims an inspection it did not complete) and
abandoning tasks partway.

### 4. Verification and the trust score

- **Cross-checks.** A fraction of inspections, chosen deterministically from the
  task (for example the most critical assets plus a seeded audit share), require
  a second, independent inspection by a different drone. If the two reports
  disagree, a third inspection breaks the tie and the outlier is suspect, as in
  `Initial-Plan.md`.
- **Trust** is an EWMA over each drone's cross-check outcomes: agreeing with the
  majority moves it toward 1, disagreeing moves it toward 0. It is not learned.
- **Trust in bidding.** A low-trust drone's bids on critical work are
  discounted, so verified drones take it. This is a term in the bid, evaluated
  after the safety floor like every other term.
- **Maintenance alert.** Below a threshold (0.7 to start), the manager gets a
  `MAINTENANCE_ALERT` for that drone. In the full condition the drone is also
  withdrawn for servicing (returns to base, trust and sensor reset after a fixed
  service time).

### 5. The experiment

Conditions, on the same seeds and faults:

| Condition | Cross-checks | Trust in bids | Maintenance pull |
|---|---|---|---|
| `no_trust` | none | no | no |
| `crosscheck` | yes | no | no |
| `trust_bids` | yes | yes | no |
| `trust_full` | yes | yes | yes |
| `oracle` | — | the simulation knows which drones are faulty | yes |

Metrics: criticality-weighted defect exposure (primary), defects never found,
**time to flag a faulty drone**, **false alerts on healthy drones**, and the
cost of cross-checking (extra inspections, energy, anomaly response). Varied
over the number of faulty drones (0, 1, 2, 3) and the cross-check share.

### 6. The headroom gate, before building the full system

A scratch prototype with defects, faulty sensing and the `oracle` condition
only, against `no_trust`:

| Result | Meaning | Then |
|---|---|---|
| `oracle` cuts defect exposure substantially (≥ 20%) with 1–2 faulty drones | Faulty drones matter and knowing about them pays | Build the system above |
| `oracle` gains little | Faulty drones are drowned out by healthy ones in this world | Revisit the fault model (rate, severity) before building, and say so |

The 0-faulty-drone case also measures what cross-checking costs a healthy
fleet, the number a reviewer will ask for.

### 7. Gate result and the metric change (2026-10-12)

The gate (Finding 22) **missed on defect exposure**: an oracle that services
faulty drones the instant they fail cuts criticality-weighted exposure only 9%
and 15% with one and two faulty drones, against the 20% threshold above.
Exposure is dominated by how often an asset is revisited at all (~370 ticks
with no faulty drone), so a missed defect costs one extra revisit cycle and the
signal is diluted.

**False clears**, inspections that report a defective asset as fine, fall
62–86% under the same oracle. They are the harm trust exists to prevent: the
manager being told an asset is sound when it is not.

**Decision (Ekansh, 2026-10-12):** the primary metrics become

1. **false clears** (count, and per defect present),
2. **time to flag** a faulty drone (alert tick − fault onset), and drones never
   flagged,
3. **false alerts** on healthy drones,

with defect exposure reported as a secondary, downstream metric. This change
was made *after* seeing the gate, and the paper must say so. The alternative,
making defects escalate so exposure matters more, was rejected as tuning the
world to the claim.

The gate also showed **servicing beats exclusion**: withdrawing a faulty drone
for servicing costs 2–6% latency, dropping it from the fleet 11–46%. The full
condition therefore services drones rather than excluding them.

### 8. Implementation notes

- Trust is configured by `TrustConfig`, off by default (defect rate 0, no faulty
  drones, no cross-checks), so every existing result is unchanged. Experiment
  conditions are scenario overrides, not new policy registries: trust is a
  mechanism of the fleet, not a choice a policy makes.
- **Trust updates only on informative cross-checks.** When every report on a
  checked asset says "clear", the fleet cannot tell a healthy drone from a
  faulty one (faulty sensors miss defects; they do not invent them), so nobody's
  score moves. Agreement on a found defect raises the reporters' scores; a
  report outvoted by the majority lowers its drone's score.
- Which inspections are cross-checked is a stable hash of the seed and task, not
  a random draw, so the choice cannot perturb any stream.
- A verification inspection is an ordinary task (origin `verify`) that the
  drones which already inspected the asset may not take.

### 9. Second gate: measured readings instead of yes/no reports (2026-10-12)

The trust campaign (Finding 23) showed yes/no defect reports are too sparse a
signal: a cross-check only informs when a defect is present, so faulty drones
were flagged in at most half of runs, ~2000 ticks late, with false alerts as
common as true ones and +24–30% latency from cross-checking 30% of
inspections. **Decision (Ekansh, 2026-10-12): replace them with measured
readings**, as real inspection sensors return (crack width, temperature, a
condition score), and gate the change before building it.

**Model (fixed before running):**
- An inspection reads the asset's deviation from its known baseline: 0 when
  sound, the defect's magnitude (0.3–0.6) when defective.
- Healthy sensor: reading = truth + N(0, 0.03). Degraded sensor: reading =
  truth − 0.25 + N(0, 0.15), under-reading and noisy, so it misses most defects.
- A defect is reported when the reading exceeds 0.2.
- Two readings of the same asset agree if they differ by at most 0.1; if not, a
  third breaks the tie and any reading more than 0.1 from the median of the
  three is the outlier. Every cross-check is now informative.
- 10% of inspections cross-checked (down from 30%), everything else as in §4.

**Pass thresholds (fixed before running),** saturated world, full condition,
1–2 faulty drones, 16 seeds:

| | threshold |
|---|---|
| faulty drones flagged within the run | ≥ 80% |
| median time to flag | ≤ 600 ticks |
| false alerts on healthy drones | ≤ 0.1 per run |
| routine-latency cost vs no cross-checks | ≤ 10% |
| false clears vs no trust | ≥ 30% fewer |

**If it passes,** the measured-reading model replaces the yes/no one in
`trust.py` and the campaign is re-run. **If it fails,** claim #2 is reported as
the negative result of Finding 23 plus this one, and the paper says why.

The model changes after a failed campaign. That is disclosed, and kept honest
the same way as claim #1: the thresholds above were written and committed
before the check ran.

### 10. Measured readings implemented; citable campaign (2026-10-12)

The gate passed 4 of 5 thresholds and missed on cost: +12.3% routine latency
against a 10% limit (Finding 24). **Decision (Ekansh): report it as a
disclosed miss, not a pass**, and make the model citable.

- `TrustConfig.sensing = "reading"` selects the §9 model (`trust.read`,
  `trust.settle_readings`); the parameters are `TrustConfig` fields with the §9
  values as defaults. Defect magnitude is a stable hash of (seed, asset, tick),
  so it draws nothing. `"binary"` stays the default only so Finding 23
  reproduces; an unknown value raises.
- `experiments/configs/trust_readings.yaml`: at a 10% share, the ladder none →
  cross-checks only → trust in bids → servicing separates what each layer buys;
  the full system is swept at 3 / 5 / 10 / 20% to give the cost curve. Seeds
  1–16 of the conditions the gate ran must reproduce its CSV exactly
  (`data/runs/scratch_trust/bitcheck_readings.py`).
- **The sweep is descriptive.** It does not re-grade the gate: if a lower share
  comes in under 10%, the paper reports that alongside the miss at 10%, not in
  place of it.

### 11. Follow-up variant: targeted cross-checks (buffer 6a, 2026-10-19)

*Design and thresholds committed before any code or run. The
parameter choices (5% share, `suspect_below` 0.9) were set in advance.*

Finding 25 left a gap between two thresholds: time to flag needs a share of
~10%, latency needs ≤ 5%. This variant tests whether *where* the checks go can
close it. **It is reported beside Finding 25, never in place of it**: the 10%
uniform result stays the pre-registered outcome of claim #2.

**Why targeting should help (estimate, written before running).** In the
saturated world a drone inspects about every 36 ticks, and a degraded sensor
fails a cross-check ~84% of the time (bias −0.25, sd 0.15, agree within 0.1).
An alert needs two disagreements (trust 1.0 → 0.8 → 0.64 < 0.7). At a uniform
5% share the second disagreement costs as long a wait as the first, ~700
ticks. If a drone with a recent disagreement has *every* inspection checked,
the second costs one inspection plus its verification, ~100–150 ticks. A
healthy drone almost never disagrees (0 false alerts at k = 0, Finding 25), so
the extra checks should cost close to nothing.

**Mechanism.** One audit share for everyone, as now, plus full checking of
suspects:

- A drone is a **suspect** while its trust is below `suspect_below` = **0.9**.
  One disagreement makes a drone a suspect (1.0 → 0.8). It takes four agreements
  to clear (0.84, 0.87, 0.90, 0.92).
- An inspection is cross-checked if `_stable_unit(seed, task) < share`, where
  the share is `suspect_share` = **1.0** for a suspect and the base share for
  everyone else. The hash is the same one used today, so the uniform checks are
  a subset of the targeted ones, and `suspect_share = 0` reproduces Finding 25
  bit for bit.
- The decision is made at settle time (`sim._settle`), when the inspecting
  drone is known. The **base share is kept** because faults begin at seeded
  ticks between 500 and 1500. Targeting only drones whose evidence is thin would
  stop checking a drone with a long clean record just before its sensor fails.
- **Ceiling condition `oracle05`:** a 5% base share, plus every inspection by
  a drone that is actually faulty, from fault onset. This is as fast as any
  targeting rule can flag at that base share. It is reported, not graded.

New `TrustConfig` fields, all off by default: `suspect_share` (0.0),
`suspect_below` (0.9), `crosscheck_oracle` (False).

**Campaign** `experiments/configs/trust_targeted.yaml`: `urgency+preempt`,
worlds `anomaly` and `anomaly_spare`, 0–3 faulty drones, 20 seeds, 4000 ticks,
with defects, sensing and faults exactly as in §10. Conditions: `none`,
`full05` (uniform, for the bitcheck and the pairing), `tgt03` / `tgt05` /
`tgt10` (targeted, base share 3/5/10%) and `oracle05`. That is 2 × 6 × 4 × 20 =
960 runs. **Bitcheck:** every `none` and `full05` run must reproduce
`data/runs/trust_readings/` exactly.

**Pre-registered share: 5%.** This is the largest share at which Finding 25's
uniform checks met the latency limit (+8.5%). It was picked from published
results, before any targeted run. The 3% and 10% rows are descriptive, as in §10.

**Thresholds (fixed before running).** The §9 table is unchanged: saturated
world, `tgt05`, 1–2 faulty drones pooled, 20 seeds:

| | threshold |
|---|---|
| faulty drones flagged within the run | ≥ 80% |
| median time to flag | ≤ 600 ticks |
| false alerts on healthy drones | ≤ 0.1 per run |
| routine-latency cost vs `none` | ≤ 10% |
| false clears vs `none` | ≥ 30% fewer |

Secondary hypotheses (each reported as pass or fail):

- **H2, mechanism:** median time to flag for `tgt05` is ≥ 30% below `full05`'s.
- **H3, no healthy-fleet cost:** at k = 0, `tgt05`'s latency is within 1
  percentage point of `full05`'s.
- **H4, spare world:** `tgt05` flags ≥ 80% of faulty drones in `anomaly_spare`.
  Uniform 5% flagged 73%.

**Prediction:** latency of about +9%, so it passes. The median time to flag is
likely between 500 and 750, so that threshold is roughly a coin flip. The other
three should pass.

**Decision rules.** Whatever the outcome, it becomes a new finding, cited as a
follow-up variant. There is **no tuning round**: `suspect_below`,
`suspect_share` and the 5% share stay as above even if the result misses
narrowly, for the same reason the PPO tuning round was declined (Finding 33).

**Result (Finding 36):** 3 of 5, a fail on time to flag (789) and false
alerts (0.12). H2 fails (−27%), H3 and H4 pass. The oracle passes all five,
so the remaining gap is in noticing a faulty drone's first disagreement, which
a disagreement-triggered rule cannot shorten.

**Rejected: a plausibility check on readings.** A degraded sensor reads
negative deviations that a healthy one almost never produces, so a range check
would flag it with no cross-check at all. That result would come from the noise
model fixed in §9, not from the fleet, and it would make claim #2 trivial.

## Consequences

- The trust seam is implemented in phase (Step 8); the "do not implement"
  entry for trust is retired once this is accepted.
- A second random stream enters the simulation. It is seeded from the run seed
  and used only for sensing outcomes, so runs stay reproducible and the world
  (assets, anomalies, defects, weather) stays identical across policies.
- `schema.py` and `types.ts` change together when trust and alerts reach the
  dashboard (a trust bar per drone and a maintenance badge), the feature
  `Initial-Plan.md` asked for.
- Every existing result is unchanged at the defaults: defect rate 0, no faulty
  drones, no cross-checks, trust pinned at 1.0.

## Open questions

- **Is `redundancy_required` visible to bidders?** `Initial-Plan.md` flags the
  risk of free-riding ("someone else will catch it"). Proposed: visible, since
  bids are scored by fixed rules that cannot free-ride; revisit if trust ever
  feeds a learned policy.
- **Defect detection vs uncertainty.** Proposed: a detected defect raises the
  asset's priority and opens a repair-confirmation task; how far to model
  repair is deliberately minimal.

## Alternatives rejected

- **Trust from self-consistency only** (a drone checking itself). A degraded
  sensor is consistent with itself; only independent inspections reveal it.
- **Learned trust.** ADR 0005 specifies an EWMA. A learned score would need
  ground-truth labels the fleet does not have.
- **Modelling which drone is "actually right".** The majority rule is simpler,
  explainable on the dashboard, and correct whenever faulty drones are a
  minority.
