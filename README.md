# CAUSE — Coordinated Auction-based UAVs for Structural Evaluation

A simulated fleet of ~10 UAVs performing decentralized, auction-based inspection
of aging infrastructure, with a reinforcement-learned bidding policy and a
manager-facing web dashboard.

Semester 5 minor project.
Ekansh Arohi · Akshita Sondhi.

## The idea

Each drone decides **what to bid** on an inspection task using a learned policy
rather than a hand-tuned formula, trading off battery, route cost, how stale our
knowledge of an asset has become, and its own reliability score. Task urgency is
driven by *information value* — criticality times belief uncertainty — so the
fleet pursues what it does not know rather than only reacting to alarms.

A hard safety floor sits structurally beneath the learned policy: the policy is
never consulted for a bid that violates a safety constraint, so it cannot learn
to override one.

## Quickstart

Requires Python 3.12+.

```bash
pip install -e ".[dev]"
python -m pytest backend/tests -q      # 23 tests
python -m ruff check backend/
```

The simulation runner, server and dashboard arrive in Steps 2–3; see
`docs/roadmap.md`.

## Layout

```
backend/cause/      simulation, bidding, path planning, server
backend/tests/      pytest suite
docs/               architecture, roadmap, ADRs, paper notes
experiments/        headless experiment harness (Step 5)
frontend/           React + Vite + Leaflet dashboard (Step 3)
```

## Documentation

| | |
|---|---|
| `docs/architecture.md` | module map, tick loop, hard invariants, stub list |
| `docs/roadmap.md` | phases, current status, deferred-item tracker |
| `docs/decisions/` | ADRs — why things are the way they are |
| `Initial-Plan.md` | frozen original design document |
