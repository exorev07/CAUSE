# Running experiments

How to produce the numbers that go in the paper. The rule from
`docs/roadmap.md` stands: **no number enters the paper unless it traces to a
`data/runs/<id>/` directory.**

## The two commands

```bash
# 1. run a campaign (writes data/runs/<name>/)
python experiments/run_experiment.py --config experiments/configs/baselines.yaml --jobs 4

# 2. aggregate it into tables and figures (writes data/runs/<name>/analysis/)
python experiments/analyze.py --runs data/runs/baselines
```

`--jobs` is the number of worker processes. Runs are independent, so this scales
nearly linearly; 4 is a sensible default on a laptop.

A campaign is **resumable**: any run whose `summary.json` already exists is
skipped, so an interrupted campaign continues rather than restarting. Use
`--force` to recompute anyway, and `--dry-run` to see what would run.

## What a run is

One **run** = one `(policy, scenario, seed)` triple, simulated for a fixed
number of ticks. It writes a directory named `<scenario>__<policy>__s<seed>/`
containing:

| File | Granularity | Used for |
|---|---|---|
| `ticks.csv` | per tick | time-series figures (uncertainty, recovery curves) |
| `tasks.csv` | per task | latency distributions, wait vs. service breakdown |
| `drones.csv` | per drone | load balance, energy |
| `config.json` | once | the exact config that produced this run |
| `summary.json` | once | the headline numbers `analyze.py` aggregates |

`config.json` is what makes a run reproducible months later: seed plus config
plus command log fully determines it.

## Policies

Weakest first. The gap between consecutive rows is what each comparison
measures — see `docs/decisions/0007`.

| Policy | Bids on |
|---|---|
| `arbitrary` | nothing — a stable hash. The no-coordination floor. |
| `nearest` | proximity only |
| `fixed` | info value, path cost, battery, priority, trust |
| `learned` | *(Step 7)* — the same features, learned weights |

## Scenarios

Defined in `experiments/run_experiment.py :: SCENARIOS` as config overrides.
They live in code rather than JSON because each one exists to answer a question,
and the comment naming that question is the part that matters.

| Scenario | Perturbation | Question |
|---|---|---|
| `nominal` | — | the reference condition |
| `stress` | 110 assets, faster decay | does a better bid matter more under saturation? |
| `sparse_fleet` | 5 drones | graceful degradation with fewer bidders |
| `energy_scarce` | drain 0.08, charge 0.3 | does energy pressure separate the policies? Drones really recharge mid-run. |
| `anomaly` | `stress` + anomaly rate 0.01 | once tasks differ in urgency, does value-aware bidding answer anomalies faster? ADR 0008. |
| `anomaly_spare` | `nominal` + anomaly rate 0.01 | commitment with spare capacity, where little should matter. ADR 0011. |
| `anomaly_sparse` | `sparse_fleet` + anomaly rate 0.01 | commitment with half the fleet, where a reserve should hurt. ADR 0011. |
| `anomaly_scarce` | `energy_scarce` + anomaly rate 0.01 | commitment when energy binds, where a reserve should pay. ADR 0011. |

Adding one is three lines; a typo in an override raises `KeyError` rather than
silently running the nominal case.

## What `analyze.py` writes

Into `data/runs/<name>/analysis/`:

- `results.csv` — one row per run, nothing dropped
- `aggregate.csv` — mean, std, 95% CI and n per (scenario, policy)
- `results.md` — the comparison table for notes
- `results.tex` — the same table as LaTeX, for the paper
- `significance.csv` — Welch's t-test of every policy against `--baseline`
- `fig_metrics.{png,pdf}` — grouped bars with CI whiskers
- `fig_latency_distribution.{png,pdf}` — per-task latency box plots
- `fig_uncertainty.{png,pdf}` — fleet uncertainty over time, mean ± 1 sd

**Every figure is generated, never hand-drawn.** Re-run the campaign, re-run
`analyze.py`, and the numbers and plots update together.

## Statistics

Confidence intervals use the t-distribution, not `1.96 × sem`: at 5 seeds the
normal approximation understates the interval by roughly 30%, which would make
differences look more certain than they are.

Significance tests are **Welch's** t-test (unequal variances), because two
policies have no reason to share a variance — a weak policy is usually also a
more erratic one, and assuming equal variances inflates significance exactly
where it is least deserved.

**On seed count:** 3–5 seeds is a smoke test. The per-seed spread in this
simulation is large enough that confidence intervals overlap for most metrics
below ~15 seeds. `baselines.yaml` uses 20. If a result only appears at 5 seeds
and vanishes at 20, it was never there.

## Interpreting the nominal case

The nominal scenario is **easy**: ten drones, sixty assets, a forgiving
generation threshold. All three policies complete ~95–98% of tasks, so
completion rate separates them poorly and latency is the metric that moves.
This is expected and should be stated in the paper rather than hidden — the
stress scenarios exist because the nominal case is not discriminative.
