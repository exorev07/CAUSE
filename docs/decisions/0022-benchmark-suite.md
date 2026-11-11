# 0022 — CAUSE as a benchmark: a frozen commitment suite

**Status:** accepted 2026-11-11 (roadmap item 20) · **Date:** 2026-11-11 · **Builds on:** ADR 0019 (strategies, composite), ADR 0020 (re-auction under comms), ADR 0021 (W/S)

## Context

Claim 1 rests on many campaigns run over three weeks: the four ADR 0019 regimes, the
robustness points (item 16), the comms ranges (item 17) and the regime-map points (item 19).
Each has its own config, its own readout script and its own run directory. That is fine for
writing the paper, but nobody else can use it: there is no named set of worlds a new
commitment strategy should be run on, no single score, and nothing that says a result
obtained next month is comparable with one obtained today. Item 20 turns the campaigns into
a benchmark a reviewer, or anyone else, can run a new strategy through.

## Decision

### 1. The suite

`experiments/benchmark/suite_v1.yaml`, 37 scenarios in four groups, each written out as a
**flat** override list (no `base:`), so the suite does not depend on `SCENARIOS` in
`run_experiment.py` staying unchanged:

| Group | Scenarios | From |
|---|---|---|
| `regimes` | `anomaly`, `anomaly_spare`, `anomaly_sparse`, `anomaly_scarce` | ADR 0019 |
| `robustness` | 7 one-factor points + 2 bid-noise levels, all perturbations of `anomaly` | item 16 |
| `comms` | R = 80 / 60 / 40 / 25 and R = 60 with 20% dropout, in `anomaly` and `anomaly_spare` | item 17 |
| `regime_map` | 14 points on four axes (fleet, assets, decay, inspection time) | item 19 |

Every run is 4000 ticks, seeds 1–20. The bid function is held fixed at `urgency` (ADR 0019:
the benchmark measures commitment, not scoring). The reference strategies are the six
published ones: firm (`urgency`, Contract Net), `opportunism`, `reauction`, `preempt`,
`preempt_reauction` and CBBA bundles (`urgency+cbba`).

### 2. What "frozen" means

Three separate guards, because each catches a different kind of drift:

1. **World parameters.** The suite file pins, per scenario, the SHA-256 of the fully
   resolved `SimConfig` (seed 0, canonical JSON). A test recomputes them, so a change to a
   config default that moves any suite world fails CI instead of quietly changing the
   benchmark. Changing a world means a new file, `suite_v2.yaml`; v1 is never edited.
2. **Simulator behaviour.** A config hash cannot see a code change that alters dynamics.
   `benchmark.py verify` re-simulates a sample of stored runs and requires their summaries
   to be byte-identical (bar `wall_seconds`), the same check every speed-up since
   2026-10-18 was held to.
3. **Version.** The reference results are tagged `benchmark-v1` in git. A result is quoted
   as "CAUSE suite v1 at <commit>", and is comparable with ours while `verify` passes on
   that commit.

### 3. The score

Per scenario: the strategy's composite vs firm (ADR 0019: the mean of the paired % changes
in criticality-weighted anomaly response and mean latency; negative is better), paired by
seed, with a one-sample t-test on the per-seed composites, p < 0.05. Each scenario also
reports the **firm fleet's W/S** (ADR 0021), so a new strategy's results can be placed on
the regime axis: Finding 49 says which one-sided rule should win at each point.

Summary per strategy: significant wins / ties / losses against firm over all applicable
scenarios, and the mean composite per group. **No single number across groups.** The comms
group is ten correlated points and the regime-map group fourteen; averaging over all 37
would weight comms by how many ranges we happened to sweep. Per-group means keep that
visible.

A cell the simulator refuses (opportunism and CBBA under range-limited comms, ADRs 0017 and
0020) is **n/a**, not a loss. The runner finds them by constructing the simulation, so a
new strategy's refusals are found the same way.

### 4. Reference results without re-running them

Most reference runs already exist in the item 16, 17, 19 and ADR 0019 campaigns.
`benchmark.py import` hard-links a stored run into `data/runs/benchmark_v1/` only when its
`config.json` equals the suite's resolved config for that seed and strategy exactly; the
gaps (opportunism and CBBA at most points) are then simulated. `verify` covers the
imported runs too. Hard links, not copies: ~2 GB of CSVs would otherwise be duplicated.

### 5. One command for every paper table

Separately from the suite, `experiments/reproduce.py` reruns every citable readout script
from the run directories already on disk (no simulation) and writes an index of what it
regenerated and what was missing. The registry inside it is the experiment → config → runs
→ finding map. It is not part of the frozen benchmark: it serves the paper, and a readout
may be extended after v1 without changing any benchmark number.

## Consequences

- A new strategy is a `CommitmentPolicy` registered in `COMMITMENT_POLICIES`, then
  `benchmark.py run --strategy urgency+<name>` and `benchmark.py score` (README).
  `CommitmentPolicy.decide` can only set the knobs `Commitment` exposes (reserve, preempt,
  re-auction, switch margin, whether re-auction reopens urgent claims); a strategy needing
  a new mechanism needs a simulator change, and a suite run after it must pass `verify`.
- Changing a config default now fails a test whenever it moves a suite world. That is the
  point; the fix is a v2 suite or leaving the default alone.
- The benchmark inherits Claim 1's boundary: decommits are free (Finding 47). A strategy
  that wins here is not shown to win when a decommit costs time.
