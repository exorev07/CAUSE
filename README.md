# CAUSE — Coordinated Auction-based UAVs for Structural Evaluation

A simulated fleet of ~10 UAVs performing decentralized, auction-based inspection
of aging infrastructure, with a learned fleet *commitment* policy and a
manager-facing web dashboard.

Semester 5 minor project.
Ekansh Arohi · Akshita Sondhi.

## The idea

Drones bid for inspection tasks in a decentralized auction. Task urgency is
driven by *information value* — criticality times belief uncertainty — so the
fleet pursues what it does not know rather than only reacting to alarms.

The project's main result so far is that **commitment matters far more than
scoring**: how a drone values a task barely changes outcomes once a simple
rule prices urgency, but *whether* it takes routine work, and whether it may
drop routine work for an urgent alert, changes anomaly response by 10–30%
(`docs/paper/notes.md`, Finding 18). The learned policy therefore decides the
fleet's commitment settings — how many drones to hold in reserve, and whether
preemption is on — from load and energy signals (ADR 0011).

A hard safety floor sits structurally beneath every policy: a policy is never
consulted about a bid, reposition or preemption that violates a safety
constraint, so it cannot learn to override one.

## Quickstart

Requires Python 3.12+ and Node 20+.

```bash
pip install -e ".[dev,experiments]"
python -m pytest backend/tests -q      # 163 tests, ~12 min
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

Set `CAUSE_PRESET` before starting the backend for a demo world: `demo` turns on
trust and background anomalies (maintenance badge, shock demo); `demo_comms` adds
range-limited comms (range circles, out-of-contact drones greyed); `demo_bundles`
uses CBBA task bundles (the selected drone's queue on the map); `demo_altitude`
flies three layers with reservations (altitude readout, zone ceilings, reserved
cells). Unset, it runs the nominal config every experiment starts from.

**An experiment campaign** (see `docs/experiments.md`):

```bash
python experiments/run_experiment.py --config experiments/configs/commitment.yaml --jobs 4
python experiments/analyze.py --runs data/runs/commitment --baseline urgency
```

## Status

Steps 1–3 and 5–8 of `docs/roadmap.md` are complete, with Step 4 (demo polish)
in progress: the simulation reaches equilibrium, streams over `/ws`,
and renders on a Leaflet map with live bid explainability. The experiment
harness runs campaigns across bid, idle and commitment policies and emits the
comparison table, significance tests and figures.

Results so far (`docs/paper/notes.md`, Findings 1–38): no bid formula beats
nearest-task while every task has the same value; once anomalies make value
heterogeneous, a one-line urgency rule reaches the scoring ceiling; and letting
a drone drop routine work for an urgent alert (preemption) then cuts anomaly
response by a further 26–33%, robustly across anomaly rate, spike size, fleet
size and load. Three operational defects (stranded drones, charging churn, and
the idle effects they inflated) were found and fixed along the way, each of
which had looked like headroom for learning.

Trust (claim #2, ADR 0012): cross-checking yes/no defect reports could not
identify faulty drones (Finding 23). With measured sensor readings, cross-
checking 10% of inspections flags every faulty drone in ~650 ticks with almost
no false alerts, and servicing flagged drones cuts false all-clears ~80%, at
a ~13% routine-latency cost; urgent response is unaffected. The share trades
detection speed against cost, and no share met every pre-registered threshold
(Finding 25). The gain comes from servicing flagged drones, not from
trust-weighted bids. A follow-up variant that checks every inspection by a
suspect drone also passed 3 of 5 (Finding 36): an oracle shows the remaining
gap is the wait for a faulty drone's first disagreement.

Deconfliction (ADRs 0014, 0016): space-time reservations remove every same-cell
conflict at no cost but only about a fifth of close passes, because drones still
pass one cell apart (Finding 32). Altitude layers (inspect low, cruise high,
layer by heading) cut those passes 72%, but cost a fifth more latency. A
one-cell halo around each reservation cuts them 98% for free, and is now the
default whenever reservations are on (Finding 38).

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
