# 0011 — Commitment, not scoring: the learned policy decides reserve and preemption

**Status:** accepted, framing and schedule amended by ADR 0015 (study as core, PPO as a 3-day bounded check) · **Date:** 2026-10-11 · **Amends:** ADR 0010 (and so ADR 0005, claim #1)

## Context

ADR 0010 gated the learned bidding policy on a headroom test. The test, and the
ceiling test that followed it (`docs/paper/notes.md`, Findings 14–17), showed:

- **Bid scoring is exhausted.** `urgency(1)`, which is `nearest` plus a bonus
  for value above the generation threshold, already beats `fixed` everywhere
  (Finding 14). Optimal per-round matching and live task value add 0–5% on top
  (Finding 15).
- **Commitment is where the effects are.** Letting a drone drop a routine task
  for an urgent one (*preemption*) cuts criticality-weighted anomaly response
  27–33% under load, for 0–4% routine cost (Findings 15–16).
- **One commitment decision depends on the regime.** Keeping one drone free for
  urgent work (*reserve*) gives ~10% faster anomaly response, ~8% faster routine
  work and ~16% less energy per task when energy is scarce, and costs 4–15%
  routine latency under load (Finding 16). The gain survives every dock
  threshold tried, so it is not an operational artefact (Finding 17).

Preemption is right in every world, so it is a hand rule. Reserve is not: no
fixed setting wins everywhere, and the stakes are ~10%, several times anything
the idle or scoring decisions offered.

## Decision

**The paper's first contribution has two parts.**

1. **An empirical result:** in auction-based UAV fleets, commitment decisions
   matter far more than bid scoring. It stands on its own, and is re-measured
   on the citable campaign, not the scratch runs.
2. **Claim #1, the learned part:** a policy that decides the fleet's commitment
   settings (how many drones to hold in reserve, whether preemption is on) from
   load and energy signals, without being told the regime.

### The `CommitmentPolicy` seam

- **What it decides:** a `Commitment(reserve: int, preempt: bool)`, every K
  ticks, from a `CommitmentContext` of fleet-level signals: the `FleetEnergy`
  view plus recent recharge trips, open and urgent task counts and idle drones.
  These are fleet aggregates a ground station has; how they degrade under
  limited comms is Step 6's concern, as for `Observation`.
- **How the sim executes it:**
  - *Reserve k:* an award for routine work is refused if it would leave fewer
    than k idle drones free. The task stays open; urgent work is never refused.
  - *Preempt:* after each auction, an urgent task nobody idle could take may
    pull the nearest drone that is flying to routine work. Its routine task is
    reopened, never lost. The sortie floor is checked first, so preemption
    cannot send a drone on a trip it cannot finish.
- **Urgent** means the asset has an unresolved anomaly alert. Not a value
  cut-off: a routine task that waits long enough also gains value, and treating
  it as urgent made preemption churn (Finding 15, quick test).
- **Default:** no reserve, no preemption. Every earlier result is unchanged.
- **Determinism and safety** as for the other seams: no randomness at decision
  time, and floor checks before the policy's choice takes effect.

### Baselines

| Policy | What it shows |
|---|---|
| `urgency` bidding, no commitment | the scoring ceiling |
| + `preempt` | the near-universal hand rule (the main empirical result) |
| + `preempt_reserve` | reserve always on: best when energy is scarce, worst under load |
| + `energy_switch` | **the strong baseline:** reserve on while recharge trips are frequent |

The learned policy succeeds if it matches the best fixed setting in each regime
and beats `energy_switch` on the mixed-regime average. Matching `energy_switch`
narrows the claim to "learns the switch without the energy model", the same
honest fallback ADR 0009 named.

### Training

PPO over the commitment action (reserve ∈ {0, 1, 2} × preempt ∈ {on, off}), one
fleet-level decision every K ticks, regimes randomised per episode (load, fleet
size, energy, anomaly rate). Reward: negative criticality-weighted anomaly
response plus a routine-latency term, with the weight stated in the paper.
Evaluated on held-out parameters and the named scenarios, 20 seeds, paired tests.

## Consequences

- `urgency` becomes a permanent bid policy: the scoring baseline every
  commitment result is measured on.
- `IdlePolicy` (ADR 0009) stays as built, at `HOLD` by default.
- The fleet-level decision is a step away from purely per-drone policies. It is
  stated as such in the paper: the commitment settings are a fleet policy, the
  auction stays decentralized.
- The reserve mechanism is only partly explained (most of its energy saving is
  in fewer recharge cycles). Explain it before the paper is written.
- **Fallback:** if PPO cannot match `energy_switch`, the paper reports the
  commitment study with the hand switch, and the learned policy as a matched
  result. Decide by mid-November.

## Alternatives rejected

- **Learned bid weights (ADR 0010).** A one-line hand rule captures the gap.
- **Learned idle behaviour (ADR 0009).** Worth ~2–4% (Findings 12–13).
- **Per-drone commitment decisions.** Possible later; a fleet-level decision
  needs far fewer samples and is what the evidence supports.
- **Treating preemption as the learned action.** It is right everywhere, so
  learning it would only rediscover a fixed rule.
