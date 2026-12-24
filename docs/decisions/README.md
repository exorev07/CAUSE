# Decision records

One file per decision: what the problem was, what was chosen, and what was rejected. Early
ones describe plans that later ones changed; the status line at the top of each says so. "Finding N" refers to the [index of findings](../results.md#index-of-findings).

Good places to start: [0011](0011-commitment-policy.md) for the main idea,
[0019](0019-prior-commitment-strategies-as-baselines.md) for how it compares with earlier work, and
[0023](0023-cost-aware-commitment.md) for where it stops working.

| # | Decision |
|---|---|
| [0001](0001-greedy-auction-not-cbba-first.md) | Build a greedy sealed-bid auction before CBBA |
| [0002](0002-fastapi-websocket-full-frame.md) | FastAPI + WebSocket, full frames with a one-time `init` |
| [0003](0003-bidpolicy-protocol-as-rl-seam.md) | `BidPolicy` Protocol as the RL seam, with the safety floor outside it |
| [0004](0004-packaging.md) | Packaging: one `pyproject.toml`, optional extras per phase |
| [0005](0005-novelty-scope-rl-and-trust.md) | Evaluate two novelty claims: RL bid policy and trust-aware bidding |
| [0006](0006-seeded-weather-not-live-api.md) | Weather is a seeded scripted series, not a live API feed |
| [0007](0007-three-baselines-and-the-no-coordination-floor.md) | Three baselines, with an explicit no-coordination floor |
| [0008](0008-seeded-anomaly-events.md) | Seeded anomaly events, so task value is heterogeneous |
| [0009](0009-rl-action-space-idle-behaviour.md) | The learned policy decides idle behaviour, not only bid scores |
| [0010](0010-learned-policy-targets-urgency-tradeoff.md) | The learned policy targets the urgency trade-off, gated on measured headroom |
| [0011](0011-commitment-policy.md) | Commitment, not scoring: the learned policy decides reserve and preemption |
| [0012](0012-trust-aware-bidding.md) | Trust-aware bidding: latent defects, cross-checked inspections, drone maintenance alerts |
| [0013](0013-comms-layer.md) | Comms layer: range-limited links, component-local auctions, delayed reports |
| [0014](0014-space-time-reservations.md) | Space-time reservations and the separation-conflict metric |
| [0015](0015-claim-1-study-core-bounded-ppo.md) | Claim #1: the commitment study is the core; PPO is a bounded check |
| [0016](0016-2-5d-altitude.md) | 2.5D altitude: inspect low, cruise high, layer by heading |
| [0017](0017-cbba-task-bundles.md) | CBBA task bundles: planning past the current task, gated on a measured ceiling |
| [0018](0018-two-tier-grid-coarse-tier.md) | Two-tier grid knowledge, coarse tier: each drone plans on the zones it knows |
| [0019](0019-prior-commitment-strategies-as-baselines.md) | Prior commitment strategies as baselines, a task-value spread sweep, and the scoring × commitment factorial |
| [0020](0020-reauction-under-comms.md) | Re-auction under range-limited comms |
| [0021](0021-predict-the-regime-map.md) | Predict the regime map from the firm fleet's queueing delay |
| [0022](0022-benchmark-suite.md) | CAUSE as a benchmark: a frozen commitment suite |
| [0023](0023-cost-aware-commitment.md) | Cost-aware two-sided commitment: price each decommit's hold where it is chosen |
