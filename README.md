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

The project's main result is that **commitment matters far more than scoring**:
once a one-line rule prices urgency, no bid formula moves anomaly response by more
than a few percent, but *whether* a drone may drop work it has taken moves it by
tens of percent (Findings 18, 43). Which commitment rule wins depends on load:
dropping routine work for an urgent alert (preemption) wins when the fleet is
saturated, re-auctioning after every completion wins when it has slack, and the
plain auction's queueing delay predicts which: preemption wins once a task waits
longer for a drone than it takes to serve (W/S > 1, ADR 0021). Doing both
(`preempt_reauction`) beats firm commitment by 18–23% in every regime tested and
preemption alone everywhere; it beats re-auction under load and matches it with
slack. The boundary: all of this assumes decommitting is cheap; once a decommit
costs about a quarter of a task's latency, firm commitment wins again.

A hard safety floor sits structurally beneath every policy: a policy is never
consulted about a bid, reposition or preemption that violates a safety
constraint, so it cannot learn to override one.

## Quickstart

Requires Python 3.12+ and Node 20+.

```bash
pip install -e ".[dev,experiments]"
python -m pytest backend/tests -q      # 346 tests, ~4 min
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

## The benchmark

CAUSE ships a frozen scenario suite for comparing fleet **commitment** strategies
(ADR 0022): 37 worlds in four groups (load regimes, one-factor robustness points
and bid noise, range-limited comms, and a regime map over fleet size, asset count,
decay rate and inspection time), 20 seeds x 4000 ticks each, with the bid function
held fixed. Six published strategies are the reference: firm commitment (Contract
Net), opportunism, re-auction, urgency-gated preemption, preemption plus
re-auction, and CBBA bundles.

```bash
python experiments/benchmark.py check            # the suite's worlds are unchanged
python experiments/benchmark.py run --jobs 8     # simulate the reference strategies
python experiments/benchmark.py score            # leaderboard.md / .csv / figure
```

A strategy is scored in each world by its composite against firm commitment: the
mean of the paired % changes in criticality-weighted anomaly response and mean
latency (negative is better), paired by seed, with a t-test at p < 0.05. Every
world also reports the firm fleet's **W/S** (mean wait for an award over mean
service time), which places it on the regime axis. The summary gives wins, ties
and losses against firm and the mean composite per group, never one number across
groups. A world the simulator refuses for a strategy (opportunism and CBBA under
range-limited comms) is n/a, not a loss.

"Frozen" means three things: each world's resolved config is pinned by a SHA-256
in [experiments/benchmark/suite_v1.yaml](experiments/benchmark/suite_v1.yaml) and
checked by a test; `benchmark.py verify` re-simulates a sample of stored runs and
requires byte-identical output; and results are quoted against a commit. A change
to any world is a new suite file, never an edit.

### Adding a commitment strategy

A strategy is a `CommitmentPolicy` ([backend/cause/bidding/commitment.py](backend/cause/bidding/commitment.py)):
a `name` and a `decide(ctx) -> Commitment` called every few ticks with fleet-level
signals only (`CommitmentContext`: battery summary, open and urgent task counts,
idle drones, recent recharges). It must be deterministic given its context: no
randomness at decision time, or two strategies at the same seed stop seeing the
same world. The simulation executes the settings it returns, and the safety floor
is always checked first.

```python
class SurgePolicy:
    """Preempt only while urgent work is piling up; re-auction otherwise."""

    name = "surge"

    def decide(self, ctx: CommitmentContext) -> Commitment:
        surge = ctx.open_urgent > ctx.idle_drones
        return Commitment(preempt=surge, reauction=not surge)
```

1. Register it in `COMMITMENT_POLICIES` in [backend/cause/sim.py](backend/cause/sim.py).
   If it cannot run with bundles or range-limited comms, add it to
   `_NO_BUNDLE_COMMITMENT` / `_NO_COMMS_COMMITMENT`; the simulator then refuses
   those worlds and the benchmark reports them as n/a.
2. `python experiments/benchmark.py run --strategy urgency+surge --jobs 8`
   (firm is run too if missing, since every score is paired against it).
3. `python experiments/benchmark.py score`: the new strategy joins the leaderboard.

`decide` can only set what `Commitment` exposes: a reserve of idle drones,
preemption, re-auction after completions, a switch margin (opportunism), and
whether re-auction may reopen urgent claims. A strategy that needs a new
mechanism needs a simulator change; after one, run `benchmark.py verify` to show
the reference results still reproduce.

**Every paper table**, regenerated from the stored runs in one command (no
simulation): `python experiments/reproduce.py` (`--list` shows which campaign and
readout each table comes from).

## Status

Steps 1–8 of `docs/roadmap.md` are complete and the benchmark suite is released
(ADR 0022); the paper is next. The simulation reaches equilibrium, streams over
`/ws`, and renders on a Leaflet map with live bid explainability, manager
controls, record/replay and a shock-recovery demo. The experiment harness runs
campaigns across bid, idle and commitment policies and emits the comparison
table, significance tests and figures.

Commitment (claim #1, ADRs 0011, 0019–0021) is summarised under "The idea": the
two-sided rule holds across seven robustness factors, under noisy bids and with
range-limited comms down to a 40-cell range (Findings 45–46), and stops paying
once decommits cost time (Findings 47–48). An optimal (Hungarian) winner
determination adds nothing over the greedy auction (Finding 34), and a PPO
commitment policy only matched a hand rule (Finding 33).

Earlier results (Findings 1–21): no bid formula beats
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
| `docs/architecture.md` | module map, tick loop, hard invariants, stub list |
| `docs/roadmap.md` | phases, current status, deferred-item tracker |
| `docs/experiments.md` | how to run a campaign and read its output |
| `docs/decisions/` | ADRs — why things are the way they are |

Research notes (the numbered Findings cited in the ADRs and code comments, the literature
review, paper planning) are kept outside the repository.
