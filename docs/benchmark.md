# Benchmark

CAUSE ships a frozen set of worlds for comparing fleet **commitment** strategies: the rules for when
a drone may drop a task it has won. The bid formula is held fixed, so only commitment varies.

| Group | Worlds | What varies |
|---|---|---|
| `regimes` | 4 | load and energy |
| `robustness` | 9 | anomaly rate and size, fleet size, asset count, noisy bids |
| `comms` | 10 | radio range and dropped links |
| `regime_map` | 14 | fleet size, asset count, decay rate, inspection time |

Each world runs for 4000 ticks on 20 seeds. The design is in
[ADR 0022](decisions/0022-benchmark-suite.md).

## Leaderboard

Change against firm commitment (never dropping a task). Negative is better. Wins, ties and losses
count worlds, at p < 0.05.

| Strategy | Wins | Ties | Losses | n/a | `regimes` | `robustness` | `comms` | `regime_map` |
|---|---|---|---|---|---|---|---|---|
| **`preempt_reauction`** | **37** | 0 | 0 | 0 | **-21.2%** | **-25.7%** | **-18.4%** | **-26.2%** |
| `preempt` | 33 | 4 | 0 | 0 | -7.4% | -15.8% | -8.4% | -11.8% |
| `reauction` | 32 | 5 | 0 | 0 | -15.8% | -12.0% | -8.4% | -19.7% |
| `opportunism` | 25 | 2 | 0 | 10 | -7.6% | -10.2% | n/a | -11.4% |
| `cbba` | 19 | 7 | 1 | 10 | -11.7% | -5.4% | n/a | -15.9% |

- **Score:** the mean of the paired % changes in criticality-weighted anomaly response and in mean
  latency, paired by seed. There is no single number across groups, because that would weight each
  group by how many worlds it happens to hold.
- **n/a:** the simulator refuses that strategy in that world. It doesn't count as a loss.
- **Load:** each world also reports the firm fleet's W/S, the mean wait for a drone over the mean
  time to serve a task. Above 1, preemption tends to win; below 1, re-auctioning does
  ([ADR 0021](decisions/0021-predict-the-regime-map.md)).
- **Dropping a task is free** in every world here. Results change when it isn't
  ([ADR 0023](decisions/0023-cost-aware-commitment.md)).

## Run it

```bash
python experiments/benchmark.py check            # the worlds are unchanged
python experiments/benchmark.py run --jobs 8     # simulate the reference strategies
python experiments/benchmark.py score            # leaderboard.md, .csv and a figure
```

A full run is about 4000 simulations. It can be interrupted and picks up where it stopped. Output
goes to `data/runs/benchmark_v1/`.

## Add a strategy

A strategy is a `CommitmentPolicy`
([commitment.py](../backend/cause/bidding/commitment.py)): a `name`, and a `decide(ctx)` called every
few ticks with fleet-level signals only (battery summary, open and urgent task counts, idle drones,
recent recharges). It must be deterministic given its context: a strategy that draws random numbers
changes the world it is being compared in.

```python
class SurgePolicy:
    """Preempt only while urgent work is piling up; re-auction otherwise."""

    name = "surge"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        surge = ctx.open_urgent > ctx.idle_drones
        return Commitment(preempt=surge, reauction=not surge)
```

1. Register it in `COMMITMENT_POLICIES` in [sim.py](../backend/cause/sim.py). If it can't run with
   bundles or limited radio range, add it to `_NO_BUNDLE_COMMITMENT` or `_NO_COMMS_COMMITMENT`, and
   the benchmark will report those worlds as n/a.
2. Run it: `python experiments/benchmark.py run --strategy urgency+surge --jobs 8`. Firm commitment
   is run too if it's missing, as every score is paired against it.
3. Score it: `python experiments/benchmark.py score`.

`decide` can set only what `Commitment` exposes: a reserve of idle drones, preemption, re-auction,
a switching margin, whether re-auction may reopen urgent work, and whether to count the cost of a
drop. Anything else needs a simulator change; after one, run `benchmark.py verify` to show that
stored results still reproduce.

## What "frozen" means

- Each world's full config is pinned by a SHA-256 in
  [suite_v1.yaml](../experiments/benchmark/suite_v1.yaml), and a test checks it.
- `benchmark.py verify` re-simulates a sample of stored runs and requires byte-identical output.
- Quote results as "CAUSE suite v1" with the commit. The reference results are tagged
  `benchmark-v1`.

A changed world is a new suite file, never an edit to this one.
