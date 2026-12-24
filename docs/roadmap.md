# Roadmap

What was built, in what order, and what is left. The reasoning behind each step is in the
[decision records](decisions/); the numbers are in [results.md](results.md).

## Done

| Step | Scope | Records |
|---|---|---|
| 1 | Config, domain types, grid, A* planner, asset beliefs | [0004](decisions/0004-packaging.md) |
| 2 | Drones, auction, tick loop, seeded weather, metrics | [0001](decisions/0001-greedy-auction-not-cbba-first.md), [0003](decisions/0003-bidpolicy-protocol-as-rl-seam.md), [0006](decisions/0006-seeded-weather-not-live-api.md) |
| 3 | FastAPI server, WebSocket stream, React dashboard | [0002](decisions/0002-fastapi-websocket-full-frame.md) |
| 4 | Dashboard: demo presets, shock recovery, record and replay | |
| 5 | Experiment harness, baselines, anomaly scenarios | [0007](decisions/0007-three-baselines-and-the-no-coordination-floor.md), [0008](decisions/0008-seeded-anomaly-events.md) |
| 6 | Range-limited comms, space-time reservations | [0013](decisions/0013-comms-layer.md), [0014](decisions/0014-space-time-reservations.md) |
| 7 | Commitment policies, with PPO as a bounded check | [0011](decisions/0011-commitment-policy.md), [0015](decisions/0015-claim-1-study-core-bounded-ppo.md) |
| 8 | Trust-aware maintenance: cross-checks, alerts, servicing | [0012](decisions/0012-trust-aware-bidding.md) |

### Later items

Code comments and configs cite these by number.

| Item | Scope | Outcome |
|---|---|---|
| 5 | Preemption dose-response | Finding 35 |
| 6a | Targeted cross-checks for trust | Finding 36 |
| 12 | 2.5D altitude layers | Findings 37–38, [ADR 0016](decisions/0016-2-5d-altitude.md). Off by default |
| 13 | CBBA task bundles | Findings 39–40, [ADR 0017](decisions/0017-cbba-task-bundles.md). Off by default |
| 14 | Two-tier grid knowledge | Finding 41, [ADR 0018](decisions/0018-two-tier-grid-coarse-tier.md). Failed its gate, not built |
| 15 | Lazy pricing for re-auction | About 14x faster in saturated worlds, with byte-identical output |
| 16 | Robustness of the two-sided rule, and noisy bids | Finding 45 |
| 17 | Re-auction under range-limited comms | Finding 46, [ADR 0020](decisions/0020-reauction-under-comms.md) |
| 18 | Cost of decommitting | Findings 47–48 |
| 19 | Predicting which commitment rule wins | Finding 49, [ADR 0021](decisions/0021-predict-the-regime-map.md) |
| 20 | Frozen benchmark suite | Finding 50, [ADR 0022](decisions/0022-benchmark-suite.md) |
| 21 | Cost-aware commitment | Finding 51, [ADR 0023](decisions/0023-cost-aware-commitment.md) |

## Not done

- **Misestimated decommit cost.** The cost-aware rule is told the true cost. How far off can the
  estimate be before the rule stops paying?
- **Cost-aware rule under range-limited comms.** Allowed, but untested. It reads every drone's
  state, which a ground station out of contact would not have.
- **Real assets.** Power lines and substations from OpenStreetMap in place of generated ones.
- **A second domain.** The same commitment-by-scoring experiment somewhere without flight or
  batteries, to see whether the result is about UAVs or about commitment.

## Two rules

- No number is quoted unless it traces to a `data/runs/<id>/` directory.
- Figures are generated from run data, never drawn by hand.
