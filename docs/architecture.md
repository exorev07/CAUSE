# CAUSE — Architecture

The authoritative technical reference for this repo. `CLAUDE.md` is a local,
untracked convenience file; **this** document is what survives a fresh clone, so
anything that must not be lost belongs here.

Design rationale for individual choices lives in `docs/decisions/`. The phase
plan and the deferred-item tracker live in `docs/roadmap.md`.

---

## What the system is

A simulated fleet of ~10 UAVs performing decentralized, auction-based inspection
of aging infrastructure, with a manager-facing web dashboard. The research
contribution is in **what a drone bids**, not in how it flies: path planning and
conflict resolution are deliberately classical.

## Data flow

```
                    ┌──────────────────────────────────────┐
  manager commands  │  FastAPI  server.py   (asyncio)      │
  ───────────────►  │   /ws  ── full-frame JSON @ 5 Hz ──► │ ──► React + Leaflet
                    │        ▲                             │
                    └────────┼─────────────────────────────┘
                             │ build_frame(state)
                    ┌────────┴─────────────────────────────┐
                    │  sim.py :: Simulation.tick()         │
                    │  belief → tasks → auction → plan →   │
                    │  move → execute → battery → metrics  │
                    └───┬────────┬─────────┬────────┬──────┘
                        │        │         │        │
                   assets.py  tasks.py  bidding/  planner.py
                   (belief)             (THE SEAM)  (A* + grid)
```

## Module map (`backend/cause/`)

| Module | Responsibility |
|---|---|
| `config.py` | Every tunable + the seed. One run = one `SimConfig` + a command log. |
| `types.py` | Domain dataclasses and `StrEnum`s. Pure data. |
| `grid.py` | Occupancy, no-fly zones, cell↔lat/lon transform, `ReservationTable` ((cell, tick slot) → holders). ADR 0014. With `layers > 1`, vertical edges and the layer preferences (low flight, flying against a cruise layer's direction) as edge costs; `Vertical` holds the climb physics, `edge_flight` / `flight_cost` the physical cost. ADR 0016. |
| `planner.py` | A* over the grid; returns real route cost for route-aware bidding. `plan_timed()`: windowed cooperative A* with hovering, and `route_slots()`, the one occupancy rule search and reservations share. ADR 0014. `Path.cost` is what A* minimised; `Path.flight_cost` is distance plus climb energy, what bids and the floor read. Close-inspection assets are approached level. ADR 0016. |
| `separation.py` | Loss-of-separation metric: closest approach within each tick, events by location. Read-only, always on. ADR 0014. In 3D when there are layers (ADR 0016). |
| `assets.py` | Active-sensing belief dynamics; `inject_information` is the one entry point. |
| `tasks.py` | Task generation from info-value; manager-region decomposition. |
| `anomalies.py` | Seeded uncertainty spikes that make task value heterogeneous. ADR 0008. |
| `trust.py` | Latent defects, fallible inspections (yes/no reports or measured readings), cross-check majority rule, EWMA trust, maintenance alerts. ADR 0012. |
| `bidding/policy.py` | `Observation`, `BidContext`, `BidPolicy` — **the RL seam**. |
| `bidding/features.py` | `encode(ctx)`; shared by the fixed formula and (later) the learned policy. |
| `bidding/fixed.py` | `FixedFormulaBidPolicy`, `NearestTaskBidPolicy`, and `UrgencyBidPolicy` (nearest + excess value; the scoring baseline for ADR 0011). |
| `bidding/arbitrary.py` | `ArbitraryBidPolicy` — the no-coordination floor (#0). ADR 0007. |
| `bidding/idle.py` | `IdleContext`, `IdlePolicy`, `HOLD`/`ANTICIPATE` — **the second RL seam** (idle behaviour). ADR 0009. |
| `bidding/safety.py` | `SafetyFloor` — hard, non-overridable no-bid and no-reposition predicates. |
| `bidding/auction.py` | `GreedyAuction` — single-round sealed-bid with greedy dedup. `resolve_optimal` (Hungarian, needs scipy) is a reference selected by `auction.resolver`, not the system under study (Finding 34). `resolve_bundles` (resolvers `cbba`, `cbba_firm`) builds task bundles, CBBA's converged allocation as sequential greedy (ADR 0017, Finding 40). Bundle bids still go through `Simulation._price` (floor → planner → policy), priced on arrival time via `BidContext.lead_cells`. Off by default; refuses comms. `resolve_lazy` is greedy without pricing bids that cannot change the outcome: with a `route_monotone` policy (`nearest`, `urgency`, `fixed` with non-negative weights) each admitted pair is first scored on the octile lower bound of its route, and A* runs only where the bound could still win or be a runner-up. The awards, their order and the runner-ups are exactly greedy's (tested on random rounds and end to end); the floor still runs on every pair before anything is planned. Roadmap item 15. |
| `drone.py` | State machine, battery model, movement along a path. |
| `staging.py` | Executes idle options: where an anticipating drone waits. |
| `bidding/commitment.py` | `CommitmentPolicy` — reserve and preemption settings, **the third RL seam** (claim #1). ADR 0011. |
| `sim.py` | Owns `SimState`; `tick()` is the ordered loop below. |
| `metrics.py` | CSV logging. On from the first run, not bolted on later. |
| `schema.py` | Pydantic models for every frame and command — the wire contract. |
| `server.py` | FastAPI app, `/ws`, broadcast loop. |

## Outside the package

| Path | Responsibility |
|---|---|
| `experiments/run_experiment.py` | Campaign runner: `(policy, scenario, seed)` triples, parallel and resumable. Owns `SCENARIOS`. |
| `experiments/analyze.py` | Runs → `results.csv`, markdown + LaTeX tables, Welch t-tests, figures. |
| `experiments/configs/*.yaml` | Campaign definitions. `baselines.yaml` is the paper's table. |
| `experiments/rl/` | PPO over the commitment seam (ADR 0015): gym env, calibration gate, training, numpy export, pre-registered scoring. Needs the `rl` extra; the sim and tests do not. |
| `frontend/src/` | React + Vite + Leaflet dashboard. `types.ts` mirrors `schema.py`. Layout and design rules (monochrome chrome, colour only means data): `frontend/README.md`. |
| `data/runs/` | Run output. **Gitignored** — regenerate from a config, never commit. |

How to run a campaign and read its output: `docs/experiments.md`.
Results and their interpretation: `docs/paper/notes.md`.

## The tick loop (`sim.py :: Simulation.tick()`)

Order matters and is deliberate:

1. **Belief / environment** — apply queued commands, step weather, grow asset uncertainty, spawn anomalies;
   spawn hidden defects, start scheduled drone faults, return serviced drones (ADR 0012)
2. **Task generation** — info-value threshold crossings become tasks; expire stale ones
2a. **Comms** (ADR 0013, off by default) — build the range/dropout graph; ground syncs with
   every drone it can reach (late reports in, abandoned claims reopened, conflicting claims
   settled: higher bid keeps it); each component pools what its members believe is open
2b. **Commitment** — every K ticks, `commitment_policy.decide()` sets the reserve and preemption
   settings from fleet-level signals (ADR 0011). `tick()` is `begin_tick()` (1–2a), this step,
   then `finish_tick()` (2b2–8); the RL env calls the same three pieces so it can stop here
2b2. **Re-auction** (ADR 0019; `reauction`, `preempt_reauction`, `preempt_reauction_keep`,
   `preempt_reauction_cost`) — if a
   task completed since the last auction, every drone flying to unstarted work releases it (under
   `preempt_reauction_keep`, `Commitment.reauction_urgent = False`, urgent work is kept: Finding 48),
   before reservations; after the auction (3a)
   a drone that won its own task back keeps its original claim, and only real changes count as churn.
   Under comms (ADR 0020) only the components holding a drone freed since the last step
   re-auction; out of ground contact the release stays in the component's open set until a sync,
   and a winner carries the drones it took over from, so ground reads the handover as no conflict
2c. **Reservations** (ADR 0014, off by default) — each drone, in id order, rolls its
   (cell, slot) claims forward over the window, plus a one-cell halo around them
   (`reservations.halo`, the default since Finding 38); a route that now clashes with a claim it can
   see (its comms component) is replanned around it. Bids stay on the plain planner; every
   route a drone is *given* (award, replan, staging, lost-link, return) is reserved at once
3. **Auction** — safety floor → A* → sortie-feasibility floor → `policy.score()` → `GreedyAuction.resolve()`,
   once per comms component over the tasks it believes open (one component with comms off)
   (a drone still topping up on the charger, below `min_battery_to_leave_charger`, bids on
   urgent work only: Finding 19)
   (a routine award that would eat into the reserve is refused; urgent work never is)
3b. **Preempt** — if on, an urgent task nobody idle took may pull the nearest drone off
   routine work; sortie floor first, the routine task reopened. Only a drone that knows the task
   is open can be pulled (ADR 0013). Under `preempt_reauction_cost` (`Commitment.price_holds`,
   ADR 0023) a decommit's hold is priced where it is chosen: preempt only if the drone, hold
   included, beats `_soonest_free` (the soonest busy drone) to the task; and in step 3 a bid
   carries `_hold_lead` ticks in `lead_cells` (a released drone switching, a released task
   changing hands, a held drone's remaining hold). 0 at k = 0, so the auction is then unchanged
3b2. **Switch** (ADR 0019, `opportunism` only) — a task newly open since the last step (and
   not taken by an idle drone) is offered to drones flying to routine work; one switches if it
   bids better by `commitment.switch_margin`. Floor first, urgent work never dropped, largest gain first
3c. **Comms views** — drones ground hears leave the tick knowing its ledger, this tick's awards included
4. **Replan** — anyone whose `grid_rev_seen` is stale, or whose path is invalid
   (repositioning drones included)
4b. **Idle** — reposition floor → lost-link return (comms on: a stranded idle drone heads for
   the nearest base) → `idle_policy.decide()` → the sim executes the option.
   Repositioning drones stay `IDLE`, so they remain biddable; `HOLD` is a no-op
5. **Movement** — advance along path, update heading; a repeated waypoint is one tick of hover;
   a waypoint on another layer is reached by climbing or descending first, `ticks_per_layer`
   per layer, billed at `drain_climb` going up (ADR 0016). Arrival needs the cell's altitude
   A drone held by a decommit (`commitment.decommit_cost_ticks` = k, off at 0: a preempt, a
   switch or a re-auction that changed its task holds it k ticks; winning its own task back is
   free) does not move; a safety return is never held. Refuses reservations (roadmap item 18)
6. **Execution** — arrival → inspecting → completion resets asset uncertainty (out of ground
   contact, the result is sensed now but queued, and resets ground's belief on delivery). With trust on, the
   drone first *reports*: a faulty sensor may miss a defect (a false clear); a cross-checked
   inspection requests an independent verification task, and a settled check moves trust
   scores and can raise a maintenance alert or withdraw the drone for servicing
6b. **Separation** — score this tick's motion for loss of separation (read-only)
7. **Battery & safety** — drain, forced return, grounding, recharge; an idle drone
   that cannot afford a half-map sortie docks rather than waiting (Finding 12)
8. **Metrics** — one CSV row per tick
9. **Broadcast** — every `broadcast_every` ticks

Two orderings are load-bearing:

- **The safety floor is evaluated before any policy call.** The policy is never
  consulted for a bid the floor forbids, so it *cannot* learn to override it.
  This makes the paper's claim ("RL shapes bidding within hard safety bounds")
  structurally true rather than merely asserted.
- **Manager commands apply only at step 1.** A run is therefore reproducible
  from `(seed, command log)`, which is what makes experiments replayable.

## Hard invariants

Breaking any of these is a bug, not a style preference:

1. **`types.py` imports nothing from its siblings.** It is the bottom of the
   dependency graph.
2. **`schema.py` and `frontend/src/types.ts` change together.** Bump
   `schema_version` on any breaking change.
3. **Nothing bypasses `BidPolicy` to score a bid.** The auction depends only on
   the Protocol. Likewise nothing moves an idle drone except via `IdlePolicy`,
   and nothing refuses or preempts work except via `CommitmentPolicy`. One
   operational exception, placed like the floor (before the policy): the
   **lost-link return** sends an idle drone that is out of ground contact and
   knows of no open task towards the nearest base (ADR 0013, Finding 29).
4. **The safety floor is checked before the policy, never after.** See above.
   This holds for every seam: `may_reposition()` runs before an idle
   decision, and `check_sortie()` before any preemption takes effect.
   **No safety decision takes a comms input**: return, recall, the floor and the
   wind check are per-drone, so a drone out of contact still gets home (ADR 0013).
   **Reservations never refuse a flight**: with no reserved route a drone flies the
   plain one, and a returning drone may detour but never hover (ADR 0014).
5. **All randomness goes through `state.rng`** (or an explicitly passed
   `np.random.Generator`). No bare `random.*`, no implicit global seeding —
   reproducibility is a paper requirement.
   **Except inside a `BidPolicy`, `IdlePolicy` or `CommitmentPolicy`, which must draw no randomness at all.** A
   policy is required to be deterministic given a `BidContext`, and drawing
   from `state.rng` at score time would advance the shared stream, putting each
   policy in a *different world* at the same seed and invalidating every
   cross-policy comparison. A policy needing arbitrary-looking values hashes
   its inputs instead — `bidding/arbitrary.py`, ADR 0007. Python's built-in
   `hash()` is salted per process and is equally unusable.
   **Trust has streams of its own** (`defect_rng`, `sense_rng`, a fault
   schedule), each seeded from the run seed. Which drone inspects what depends
   on the policy, so sensing draws must never touch the shared stream; the world
   (assets, anomalies, defects, weather) stays identical across policies. Which
   inspections are cross-checked is a stable hash, not a draw; targeting a
   suspect drone raises the share against the same hash (§11). ADR 0012.
   **Comms dropout is a hash too** (`comms.link_up`): whether a link fails at a
   tick must not depend on where the policy flew the drones. ADR 0013.
6. **Bid `components` are always populated.** They are the explainability panel
   and the paper's interpretability section; keeping them is free.
7. **The backend owns the coordinate transform.** The frontend never converts
   cells to lat/lon itself.
8. **Bids and the floor read `Path.flight_cost`, never `Path.cost`.** With
   altitude layers, `cost` carries layer preferences (ADR 0016 §3); reading it as
   energy would distort the sortie floor. Flat, the two are equal.

## Deliberate stubs (do NOT "helpfully" implement these)

Each is a named seam whose later implementation is additive. Implementing one
early, out of phase, is how scope quietly explodes — check `docs/roadmap.md`
first.

| Stub | Where | Lands in |
|---|---|---|
| Weather is a scripted series | `weather.py` | stays scripted — see ADR 0006 |

## Conventions

- `ruff` clean, 100-column lines, full type hints, `from __future__ import annotations`
- `snake_case` on the wire; `StrEnum` values are the JSON values
- Tests live in `backend/tests/`, run with `python -m pytest backend/tests -q`
