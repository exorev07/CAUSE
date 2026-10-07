# 0008 — Seeded anomaly events, so task value is heterogeneous

**Status:** accepted · **Date:** 2026-10-07

## Context

The 2026-10-05 and 2026-10-07 campaigns (`docs/paper/notes.md`, Findings 2 and
7) showed that no hand-crafted bid formula beats `nearest`: not the re-tuned
battery term, not live info value, not a reward-rate score. The cause is the
environment, not the formula. Auto tasks are created the tick an asset crosses
`generation_threshold`, so every task arrives with `info_value` ≈ 0.35. With
value uniform, choosing between tasks reduces to choosing by distance, which is
what `nearest` already does.

A world where every task matters equally is also the *less* realistic one. Real
inspection fleets respond to sensor alerts, storm damage and reports from the
field, which make one asset suddenly more urgent than its neighbours.

A scratch prototype (8–16 seeds, `stress`) tested this before committing to it.
With anomalies, `fixed` reaches anomalous assets ~20% faster than `nearest`
(p < 0.001 at two anomaly rates), at a small cost on routine latency and overall
risk. That is a real trade-off, and one a learned policy can be measured on.

## Decision

Add **anomaly events** to the environment:

- Each tick, with probability `AnomalyConfig.rate`, one asset (chosen uniformly)
  receives an uncertainty spike of magnitude `U(magnitude_min, magnitude_max)`.
- The spike enters through `assets.inject_information()`, the same door as
  manager priority and sensor reports. No new task-creation path: ordinary
  generation picks up the raised belief gap.
- Randomness is drawn from `state.rng` during the environment step, before the
  auction. Policies draw nothing (ADR 0007), so the stream, and therefore the
  sequence of anomalies, is identical for every policy at a given seed.
- At `rate == 0` (the default) nothing is drawn, so every existing scenario and
  every previously recorded run stays bit-identical.
- New metric, **anomaly response time**: ticks from a spike until the asset is
  next inspected, plus a criticality-weighted variant. Mean latency over all
  tasks weights routine and urgent work equally, so it cannot see the effect.

## Consequences

- The paper reports both worlds. Without anomalies, nearest-first suffices; with
  them, value-aware bidding answers anomalies faster but pays on routine work. The
  RL claim (Step 7) becomes "learns a better point on that trade-off than a fixed
  weighting", which is testable.
- **Reviewer objection to pre-empt:** "you shaped the environment to suit your
  method." Answer: the homogeneous world is reported too, with the negative
  result, and anomaly parameters are fixed before any RL training, not tuned
  against it.
- Spikes on an asset that already has an open task do not raise that task's
  bid value, because `TaskView.info_value` is the creation snapshot. Exposing
  live value was tested and made `fixed` worse (Finding 7), so the snapshot
  stays. Response time is still measured for those spikes.

## Alternatives rejected

- **Heterogeneous criticality alone.** Criticality is already sampled per asset
  type; it is multiplied by an uncertainty that crosses the same threshold, so
  creation-time value stays ≈ 0.35 regardless.
- **Lowering `generation_threshold`.** Spreads value a little but changes the
  nominal world every existing result was measured in.
- **Scripted anomalies from a file.** Reproducible, but a fixed script is one
  sample; seeded generation gives a distribution across seeds.
