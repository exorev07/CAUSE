<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/logo-dark.svg">
    <img src="docs/images/logo-light.svg" width="88" height="88" alt="CAUSE logo, a quadcopter seen from above">
  </picture>
  <br>
  CAUSE
</h1>

<p align="center">
  <a href="https://github.com/exorev07/CAUSE/actions/workflows/ci.yml"><img alt="Tests" src="https://img.shields.io/github/actions/workflow/status/exorev07/CAUSE/ci.yml?branch=main&label=tests&labelColor=262624"></a>
  <a href="pyproject.toml"><img alt="Python 3.12 or newer" src="https://img.shields.io/badge/Python-3.12%2B-8f8d87?labelColor=262624"></a>
  <a href="frontend/README.md"><img alt="React 19" src="https://img.shields.io/badge/React-19-8f8d87?labelColor=262624"></a>
  <a href="LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-8f8d87?labelColor=262624"></a>
</p>

<h3 align="center">
  Coordinated Auction-based UAVs for Structural Evaluation
</h3>

<p align="center">
  <a href="#run-it"><b>Run it</b></a>
  &nbsp;·&nbsp;
  <a href="docs/results.md"><b>Results</b></a>
  &nbsp;·&nbsp;
  <a href="docs/architecture.md">Architecture</a>
  &nbsp;·&nbsp;
  <a href="docs/benchmark.md">Benchmark</a>
</p>

CAUSE simulates a fleet of about ten drones that inspect bridges, power lines and other
infrastructure. No planner hands out the work: the drones bid for each inspection in an auction.
We used it to ask one question: **once a drone has won a task, when should it be allowed to drop
it?**

![The CAUSE dashboard. Ten drones fly over a map of assets coloured by how out of date the fleet's knowledge of them is. A regional shock raises 14 anomaly alerts in one quadrant, the drones answer all of them within 112 ticks, and the recovery chart falls back to where it was](docs/images/dashboard.gif)

## What we found

We started by tuning what drones bid. That soon stopped making a difference, and the rule for
letting go of a task turned out to matter much more. The rules themselves come from earlier work;
what we did is test them side by side, in the same worlds, with the bid held fixed.

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/results-dark.png">
    <img src="docs/images/results-light.png" width="720" alt="Scatter chart of 37 benchmark worlds. Preempting for urgent work helps most when the fleet is overloaded, re-auctioning after each task helps most when drones are spare, and doing both beats firm commitment in every world">
  </picture>
  <br>
  <sub>Each point is one of 37 simulated worlds, averaged over 20 seeds. Lower is better. Response time
  is the mean of the change in anomaly response and in task latency.</sub>
</p>

- **Dropping routine work for an urgent alert** helps most when the fleet is overloaded.
- **Re-auctioning unstarted work after every completed task** helps most when drones are spare.
- **Doing both** beat never letting go in all 37 worlds, by 18 to 26% on average in each group of
  worlds.
- **The limit:** this holds while dropping a task is cheap. Once each drop costs a drone about a
  quarter of a typical task's time, never letting go wins again. A version that
  [counts the cost first](docs/decisions/0023-cost-aware-commitment.md) avoids most of that loss.

A reinforcement-learned policy (PPO) only matched a hand-written rule, and an optimal assignment
solver did no better than the simple auction. [All results](docs/results.md), including what
didn't work.

## What's in it

- **Simulator:** auctions, A* path planning, batteries and charging, weather, no-fly zones, limited
  radio range and faulty sensors. The same seed always gives the same run.
- **Safety floor:** hard limits on battery, wind and return distance are checked before any bidding
  policy runs, so no policy can override them.
- **Dashboard:** watch the fleet live, see why a drone won its task, flag regions, draw no-fly
  zones, trigger a shock, and save a run to replay it exactly.
- **Benchmark:** 37 frozen worlds and six reference strategies to
  [compare your own strategy](docs/benchmark.md) against.

## Run it

You need Python 3.12 or newer, and Node 20.19 or newer for the dashboard.

```bash
git clone https://github.com/exorev07/CAUSE.git
cd CAUSE
pip install -e ".[dev,experiments]"
```

### Dashboard

Start the backend, then the dashboard in a second terminal, and open http://localhost:5173.

```bash
python -m uvicorn cause.server:app
```

```bash
cd frontend
npm install
npm run dev
```

Set `CAUSE_PRESET` before starting the backend to pick a demo world:

| Preset | What it shows |
|---|---|
| `demo` | Anomalies, and drones whose sensors go bad and get flagged for maintenance |
| `demo_comms` | The same, with limited radio range |
| `demo_bundles` | The same, with each drone queueing several tasks |
| `demo_altitude` | The same, with three flight layers and reserved airspace |

```bash
CAUSE_PRESET=demo python -m uvicorn cause.server:app            # Linux, macOS
$env:CAUSE_PRESET="demo"; python -m uvicorn cause.server:app    # Windows PowerShell
```

### Without the dashboard

```bash
python -m cause.sim --ticks 4000 --seed 42 --policy urgency --commitment preempt_reauction
```

### Experiments

```bash
python experiments/run_experiment.py --config experiments/configs/quick.yaml
python experiments/analyze.py --runs data/runs/quick
```

Raw runs aren't in the repository, as they come to several gigabytes. Every campaign's config is,
so each one can be run again. [Running experiments](docs/experiments.md) explains how.

## How it works

```text
asset knowledge goes stale ─▶ task ─▶ safety floor ─▶ bids ─▶ auction ─▶ fly and inspect ─┐
            ▲                                                                             │
            └────────────────────── knowledge is fresh again ◀────────────────────────────┘
```

The longer an asset goes without a visit, the less the fleet knows about its condition. When that
uncertainty, weighted by how critical the asset is, passes a threshold, it becomes a task. Sensor
alerts and a manager flagging a region feed the same mechanism, so there is one path from "we
should look at this" to a drone in the air. [Read more](docs/architecture.md)

## Good to know

- Everything here is simulated. Nothing has flown on a real drone.
- The map is a real place, but the assets and buildings on it are generated from the seed.
- The auction runs in one process. Limited radio range decides which drones can take part in it,
  but the messages between them aren't simulated packet by packet.

## Documentation

| I want to... | Read |
|---|---|
| See every result, with its limits | [Results](docs/results.md) |
| Understand the code | [Architecture](docs/architecture.md) |
| Know why something is the way it is | [Decision records](docs/decisions/README.md) |
| Run or add an experiment | [Running experiments](docs/experiments.md) |
| Test my own commitment strategy | [Benchmark](docs/benchmark.md) |
| Work on the dashboard | [Dashboard](frontend/README.md) and [message schema](docs/message-schema.md) |
| See what's done and what isn't | [Roadmap](docs/roadmap.md) |

## Credits

Built by [Ekansh Arohi](https://github.com/exorev07) and
[Akshita Sondhi](https://github.com/akshita24101) as a semester 5 minor project, 2026.

Released under the [MIT License](LICENSE). Map data ©
[OpenStreetMap contributors](https://www.openstreetmap.org/copyright).
