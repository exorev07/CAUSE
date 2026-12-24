# Running experiments

How to run a campaign and turn it into tables and figures. One rule: **no number is quoted
unless it traces to a `data/runs/<id>/` directory.** That folder isn't in the repository, so
the run directories named below appear once you run their config. "Finding N" refers to the
[index of findings](results.md#index-of-findings).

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
| `anomalies.csv` | per anomaly | response by severity (magnitude × criticality); empty without anomalies |
| `config.json` | once | the exact config that produced this run |
| `summary.json` | once | the headline numbers `analyze.py` aggregates |

`config.json` is what makes a run reproducible months later: seed plus config
plus command log fully determines it.

## Campaigns

| Config | Runs | Question |
|---|---|---|
| `quick.yaml` | 6 | smoke test of the pipeline, not citable |
| `baselines.yaml` | 300 | bid policies across the five base scenarios (`data/runs/baselines_v4/` is the current one) |
| `commitment.yaml` | 480 | scoring vs commitment across four anomaly regimes (Findings 18, 20; `data/runs/commitment_v2/` is current). Analyse with `--baseline urgency` |
| `robustness.yaml` | 420 | does preemption's gain hold as anomaly rate, spike size, fleet size and load change? (Finding 21) |
| `trust.yaml` | 640 | trust conditions × 0–3 faulty drones, yes/no defect reports (Finding 23, negative) |
| `trust_readings.yaml` | 1120 | measured readings (ADR 0012 §10): the 10% layer ladder plus a 3/5/10/20% cross-check sweep, 0–3 faulty drones. Analyse with `trust_readings.py --runs data/runs/trust_readings` (ladder, cost curve; `--gate-csv` bitchecks against Finding 24's scratch gate) |
| `shock.yaml` | 240 | recovery after a whole-map or regional shock (Finding 26). Analyse with `recovery.py`, below |
| `comms.yaml` | 1080 | range-limited comms (ADR 0013): R = 80/60/40/25, 20% dropout, relay off, in `nominal` and `anomaly` (Finding 30; `data/runs/comms/` is current, `comms_v1/` predates the lost-link fix and is not citable). Analyse with `--baseline nearest` |
| `reservations.yaml` | 320 | space-time reservations (ADR 0014 §8, Findings 31–32): each scenario with a `_res` twin (pinned to `reservations.halo: false`, which it ran without), `nearest` and `urgency+preempt`, comms off and at R = 40 with dropout / R = 25; hypotheses pre-registered in the file. Score with `reservations.py --runs data/runs/reservations` (H1a, H1b, H2, H3 → `analysis/hypotheses.txt`) |
| `altitude.yaml` | 520 | 2.5D altitude (ADR 0016 §9, Findings 37–38): reservations only vs + halo, + three layers, + one cruise layer, layers without reservations, and three layers at R = 40 with dropout, on `anomaly` (plus `nominal` and `energy_scarce` for cost); hypotheses pre-registered in the file. Every non-halo reservations arm pins `reservations.halo: false`. Score with `altitude.py --runs data/runs/altitude` (H1b, H2, H3 and the reported arms → `analysis/hypotheses.txt`) |
| `optimal.yaml` | 320 | greedy vs optimal (Hungarian) winner determination on the same bids, with and without preemption, on the `commitment_v2/` scenarios and seeds; its greedy rows must reproduce `commitment_v2/` exactly (Finding 34). Policies take a `+optimal` suffix. Analyse with `--baseline urgency`, then `--baseline urgency+preempt`. The mechanism count (how often the two matchings differ) is `resolver_count.py`, which re-runs 160 simulations |
| `preempt_dose.yaml` | 420 | preemption dose-response (Finding 35): `urgency+preempt` with `commitment.preempt_min_severity` swept from 0 (preempt for every anomaly) to 2.0 (never, identical to `urgency`) in `anomaly`, `anomaly_scarce` and `anomaly_sparse`; hypotheses pre-registered in the file. Analyse with `dose.py --runs data/runs/preempt_dose` (table, paired tests vs bar 0, `dose_response` figure). Its bar-0 rows should reproduce `commitment_v2/`'s `urgency+preempt` |
| `cbba.yaml` | 480 | CBBA task bundles (ADR 0017 §8, Findings 39–40): greedy vs `+cbba` (replanned tails) vs `+cbba_firm`, bundles of 3, `nearest` and `urgency+preempt`, in `nominal`, `energy_scarce`, `anomaly_scarce` and `anomaly`; hypotheses pre-registered in the file. Greedy arms must reproduce `baselines_v4/` / `commitment_v2/`. `cbba_sweep.yaml` (40) adds bundles of 2 and 5 in `nominal`. Score with `cbba.py --runs data/runs/cbba --sweep data/runs/cbba_sweep` (bitcheck, table, H1–H4, sweep → `analysis/hypotheses.txt`) |
| `trust_targeted.yaml` | 960 | targeted cross-checks (ADR 0012 §11, Finding 36): a 3/5/10% audit share plus every inspection by a suspect drone (trust < 0.9), against uniform 5%, no checks and an oracle ceiling, in both trust worlds with 0–3 faulty drones; thresholds pre-registered in the ADR. Its `none` / `full05` rows must reproduce `trust_readings/`. Analyse with `trust_targeted.py --runs data/runs/trust_targeted --reference data/runs/trust_readings` (bitcheck, gate, H2–H4) |
| `prior_commitment.yaml` | 720 | published commitment strategies as baselines (ADR 0019, Finding 43): firm, `preempt`, `reauction`, `opportunism` × scoring in the four anomaly regimes. Analyse with `prior.py` |
| `value_spread.yaml` | 640 | task-value spread *w* = 0–0.3 at a load-neutral centre (ADR 0019 §B, Finding 43 H4), `nominal` and `anomaly` |
| `preempt_reauction.yaml` | 80 | the two-sided rule `urgency+preempt_reauction`, written into `data/runs/prior_commitment/` to pair with its seeds (Finding 44, exploratory) |
| `preempt_reauction_confirm.yaml` | 320 | Finding 44's confirmation on fresh seeds 21–40, pre-registered (H5a–c). Analyse with `prior.py --confirm` |
| `robustness_pr.yaml` | 800 | the two-sided rule across Finding 21's seven one-factor points plus bid noise σ = 0.1 / 0.3 (`auction.bid_noise`), pre-registered H6–H7 (Finding 45). Analyse with `robust.py` |
| `comms_pr.yaml` | 960 | re-auction under range-limited comms (ADR 0020, Finding 46): `anomaly` and `anomaly_spare` × full, R = 80/60/40/25, R = 60 with 20% dropout, pre-registered H8a–d. Analyse with `comms_pr.py` |
| `decommit_cost.yaml` | 1400 | decommitment cost sweep (roadmap item 18): `anomaly` and `anomaly_spare` × k = 0–160 ticks held per decommit (`commitment.decommit_cost_ticks`), firm / preempt / preempt_reserve / reauction / preempt_reauction, pre-registered H9a–e. Analyse with `decommit.py` (table + `analysis/decommit_cost.png`) |
| `decommit_keep.yaml` | 280 | follow-up to item 18 (Finding 48): `preempt_reauction_keep` (re-auction never reopens urgent work) over the same 14 scenarios, pre-registered H10a–e; `decommit.py` pairs it with `decommit_cost/` |
| `decommit_priced.yaml` | 280 | cost-aware two-sided rule (ADR 0023, Finding 51): `preempt_reauction_cost` (each decommit's hold priced where it is chosen) over the same 14 scenarios, pre-registered H12a–f; `decommit_priced.py` pairs it with `decommit_cost/` and `decommit_keep/` (table, oracle comparison, `analysis/decommit_cost.png`) |
| `regime_map.yaml` | 1120 | does the firm fleet's queueing delay W/S predict which one-sided commitment rule wins (ADR 0021, Finding 49)? 14 fresh points on four load axes (fleet, assets, decay, inspection time), firm / preempt / reauction / preempt_reauction, pre-registered H11a–e. Analyse with `regime.py`, which also reads the held-out points in `robustness_pr/` and `prior_commitment/` |

A campaign file may define its own scenarios as one-factor perturbations of a
built-in one, without adding them to `SCENARIOS`:

```yaml
define_scenarios:
  rate_02: {base: anomaly, overrides: {anomalies.rate: 0.02}}
```

Names may not shadow a built-in scenario, and every override is validated before
any run starts.

## The benchmark suite (ADR 0022)

`experiments/benchmark/suite_v1.yaml` freezes 37 of the worlds above (the four ADR 0019
regimes and the `robustness_pr`, `comms_pr` and `regime_map` points) as a benchmark for
commitment strategies; `experiments/benchmark.py` runs and scores it into
`data/runs/benchmark_v1/` (`leaderboard.md`, `leaderboard.csv`, `leaderboard.png`). [benchmark.md](benchmark.md)
has the scoring rule and how to add a strategy. `import` reuses stored runs from
those campaigns only when their `config.json` matches the suite exactly; `verify`
re-simulates a sample and requires byte-identical output. Never edit `suite_v1.yaml`: a
changed world is `suite_v2.yaml`.

## Regenerating every table

```bash
python experiments/reproduce.py          # every citable readout, from the stored runs
python experiments/reproduce.py --list   # which campaign and script each one uses
```

No simulation (bar the PPO scorer's 3-seed sanity check). Logs and an index of what
ran, failed or was missing go to `data/runs/reproduce/`. A new citable campaign gets a
`Readout` entry in `reproduce.py`'s registry when its readout script is written.

## Policies

Weakest first. The gap between consecutive rows is what each comparison
measures — see `docs/decisions/0007`.

A policy name has up to three parts joined by `+`: the **bid** policy, then
optionally an **idle** policy (ADR 0009) and a **commitment** policy (ADR
0011), in any order, e.g. `urgency+preempt` or `nearest+anticipate`. Omitted
parts take their defaults (`hold`, `none`), so a bare name such as `nearest`
means exactly what it meant in every earlier campaign.

**Bid policies** — how a drone values a task:

| Policy | Bids on |
|---|---|
| `arbitrary` | nothing — a stable hash. The no-coordination floor. |
| `nearest` | proximity only |
| `fixed` | info value, path cost, battery, priority, trust |
| `urgency` | proximity + value above the generation threshold. The scoring ceiling (Finding 14). |

**Idle policies** — what a drone with no task does: `hold` (default),
`anticipate` (fly toward the asset expected to need inspection soonest).

**Commitment policies** — whether to take or drop routine work:

| Policy | Reserve | Preempt |
|---|---|---|
| `none` (default) | 0 | off |
| `preempt` | 0 | on |
| `preempt_reserve` | 1 | on |
| `energy_switch` | 1 while recharge trips are frequent, else 0 | on |
| `learned` | PPO (ADR 0015), chosen every 25 ticks from the `CommitmentContext` | learned |

`learned` loads `experiments/rl/commitment_ppo.npz`, a numpy export of the PPO
actor, run greedily; set `CAUSE_COMMITMENT_WEIGHTS` to evaluate other weights.
It needs no torch.

### Training and scoring the learned policy

Needs the `rl` extra (`gymnasium`, `stable-baselines3`, `torch`):

```bash
python experiments/rl/calibrate.py --seeds 3 --jobs 4     # gates: fidelity, scale, alignment
python experiments/rl/train_ppo.py --name run1 --steps 800000 --envs 4   # ~8 h
cp data/rl/run1/commitment_ppo.npz experiments/rl/commitment_ppo.npz
python experiments/run_experiment.py --config experiments/configs/ppo_commitment.yaml --jobs 8
python experiments/rl/score_ppo.py --runs data/runs/ppo_commitment
```

Training output (checkpoints, tensorboard, `episodes.jsonl`) goes to the
gitignored `data/rl/`. `score_ppo.py` applies the pre-registered tests
(2026-10-18); the result is Finding 33.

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
| `shock` | `nominal` + whole-map priority-3 stress at tick 3000 | how fast does the fleet recover from a shock? Finding 26. |
| `shock_sparse` | `sparse_fleet` + the same shock | does recovery degrade gracefully with half the fleet? |
| `shock_region` | `nominal` + one-quadrant priority-5 stress at tick 3000 | does a local shock let value-aware scoring beat `nearest`? (No.) |
| `shock_region_sparse` | `sparse_fleet` + the same regional shock | the same, with half the fleet |

The shock itself is an event, not a config override, so it lives in
`SHOCKS` (scenario → `Shock(tick, priority, region)`) and `execute()` applies it
mid-run. Recovery numbers come from
`python experiments/recovery.py --runs data/runs/shock`: curve recovery and area
on `mean_uncertainty`, per-asset shock latency and clearance from `tasks.csv`
(primary for regional shocks, whose curve excess is near the noise), Welch
tests vs `nearest`, a definition-sensitivity table and `fig_recovery`.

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

**Trust conditions** (ADR 0012) are `TrustConfig` overrides, not policies:
`trust.sensing` (`binary` or `reading`), `trust.defect_rate`, `trust.faulty_drones`, `trust.crosscheck_share`,
`trust.update_trust`, `trust.maintenance_pull`, and for targeted checks
`trust.suspect_share`, `trust.suspect_below`, `trust.crosscheck_oracle` (ceiling only). Trust metrics: `false_clears`
(primary), `mean_time_to_flag_ticks`, `faulty_flagged`, `false_alerts`,
`weighted_defect_exposure_ticks` (secondary), `verification_tasks` (the cost).

**Comms conditions** (ADR 0013) are `CommsConfig` overrides, off by default:
`comms.enabled`, `comms.range_cells` (one range for drone–drone and drone–base
links), `comms.dropout` (per link per tick, a hash, so identical across
policies) and `comms.relay`. With an unbounded range, comms on reproduces comms
off exactly. Comms metrics: `comms_out_of_contact_share`,
`comms_tx_{heartbeat,event,request}` and `comms_tx_per_drone_tick` (overhead),
`conflicting_awards`, `duplicate_inspections`, `wasted_flight_distance`,
`late_reports`, `mean_report_delay_ticks`, `reports_undelivered`. `analyze.py`
leaves them out of the tables when they are all zero, i.e. comms were off.
Belief metrics measure **ground's** belief, so a late report raises uncertainty;
task latency is still creation → physical completion.

Metrics worth knowing beyond latency and completion: `mean_risk_exposure`
(criticality × uncertainty averaged over assets and steady-state ticks, after a
500-tick warm-up), `weighted_anomaly_response_ticks` (time from an anomaly to the
next inspection of its asset, weighted by criticality) and `preemptions`.

`final_mean_uncertainty_taskable` is computed by `analyze.py`, not the sim: final
uncertainty over only the assets the system can task on its own. About 13% of
assets have criticality below `generation_threshold` and are inspected only on a
manager flag, so they sit at 1.0 and inflate the plain mean by 0.08–0.09
(Finding 27). Use the taskable figure for any absolute uncertainty number; NaN
means a run where those assets could not be shown to be saturated.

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

The paper notes also report **paired** t-tests across seeds. Every policy sees
the same world at a given seed (policies draw no randomness, ADR 0007), so
pairing by seed is valid and removes world-to-world variance; it is the more
sensitive test. Say which one a number comes from.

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
