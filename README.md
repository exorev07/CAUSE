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

Requires Python 3.12+ and Node 20+.

```bash
pip install -e ".[dev,experiments]"
python -m pytest backend/tests -q      # 107 tests, ~3 min
python -m ruff check backend/
```

**Headless simulation** — `PYTHONPATH=backend` because the package lives there:

```bash
PYTHONPATH=backend python -m cause.sim --ticks 4000 --seed 42
```

**The live dashboard**, in two terminals:

```bash
PYTHONPATH=backend python -m uvicorn cause.server:app --reload   # :8000
cd frontend && npm install && npm run dev                        # :5173
```

**An experiment campaign** (see `docs/experiments.md`):

```bash
python experiments/run_experiment.py --config experiments/configs/baselines.yaml --jobs 4
python experiments/analyze.py --runs data/runs/baselines
```

## Status

Steps 1–3 and 5 of `docs/roadmap.md` are complete: the simulation reaches
equilibrium, streams over `/ws`, and renders on a Leaflet map with live bid
explainability. The experiment harness runs 3 baseline policies across 4
scenarios and emits the comparison table, significance tests and figures.

The first campaign (240 runs) found that the hand-tuned bid formula does **not**
yet beat a nearest-task heuristic, because its battery term is too small to
affect any auction. That is diagnosed and written up in `docs/paper/notes.md`,
and fixing it precedes the RL work.

## Layout

```
backend/cause/      simulation, bidding, path planning, server
backend/tests/      pytest suite
docs/               architecture, roadmap, ADRs, experiments, paper notes
experiments/        headless experiment harness + analysis
frontend/           React + Vite + Leaflet dashboard
data/runs/          experiment output (gitignored; regenerate from a config)
```

## Documentation

| | |
|---|---|
| `PROGRESS.md` | **start here** — current state, what's next, timeline. Temporary. |
| `docs/architecture.md` | module map, tick loop, hard invariants, stub list |
| `docs/roadmap.md` | phases, current status, deferred-item tracker |
| `docs/experiments.md` | how to run a campaign and read its output |
| `docs/paper/notes.md` | results, with every number traced to a run |
| `docs/decisions/` | ADRs — why things are the way they are |
| `Initial-Plan.md` | frozen original design document |
