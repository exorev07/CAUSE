# 0018 — Two-tier grid knowledge, coarse tier: each drone plans on the zones it knows

**Status:** proposed 2026-11-02; accepted the same day (Ekansh): H1–H3 as written, lead time as the only mitigation, gate go-ahead; **gate failed 2026-11-02** (Finding 41: exposure 2.0–4.9% at R = 40, bar 5%; out-of-contact stretches have a median of 8–11 ticks), so per §8 there is no campaign; **§1–§3 and §7 not built either** (Ekansh, 2026-11-02, amending §8's "build for fidelity": ~2 days for a model the gate shows changes almost nothing), only the §3 escape fix · superseded in part, see "Outcome" · **Date:** 2026-11-02 · **Implements:** roadmap buffer item 14, coarse tier (`Initial-Plan.md` §Path planning: "Grid knowledge is two-tier", "drones out of range at that moment keep operating on their last-known baseline until they reconnect", "base sync bounds worst-case staleness"). The fine tier (on-demand scan data) is out of scope here; see §10.

## Context

ADR 0005 deferred two-tier grid knowledge as "roughly two weeks for a distinction
invisible on the dashboard". ADR 0013 then built most of what it rests on:
connected components each tick, gossip of task knowledge, docking as a full sync,
and message overhead by traffic type. It rejected only one piece, **per-drone
stale grids**, for two reasons: no campaign edits zones, and per-drone planner
state would be costly. The planner kept using the true grid, and the paper
discloses that as an optimism.

That optimism is the one place where a comms result could be wrong in a way
that matters for safety. Today a drone out of contact learns of a new no-fly zone
the instant the manager draws it, and replans around it (`_step_replan`, keyed on
`grid.revision`). A real drone out of contact would not. It would keep flying
its old route straight through the zone. `Initial-Plan.md` calls this the
graceful-degradation failure mode and wants it measured, but nothing in the
current system can show it.

Both of ADR 0013's reasons can now be answered:

1. **No campaign edits zones.** Add seeded zone events (§4): temporary flight
   restrictions that appear and lapse, from a stream of their own, as anomalies
   and trust faults already do (ADRs 0008, 0012).
2. **Per-drone planner state is costly.** Knowledge here is an ordered log of
   zone changes, so a drone's view is one integer (§1). Views differ from the
   truth only for drones out of contact *and* only after a zone change, so very
   few distinct views exist at once, and each gets one cached grid and planner.

## Decision

### 1. Zone knowledge is a sequence number

Ground keeps the zone log: every add and remove, in order, numbered from 1. A
drone holds `zone_seq`, the last change it has applied. Its **view** is the set
of zones active after applying changes 1..`zone_seq`. Ground's view is the whole
log.

Propagation follows ADR 0013 §2 exactly. A drone in the ground component gets
the whole log that tick. A drone-only component takes the highest `zone_seq`
among its members (gossip; the log is append-only, so the highest is a superset
of the rest). Docking is in the ground component by ADR 0013 §1, so a base visit
always syncs, and staleness is bounded by time since the last contact.

With comms off, every drone always holds the whole log, which is the current
behaviour.

### 2. A drone plans, prices and replans on its own view

Everything that calls the planner on a drone's behalf uses the planner for that
drone's view: auction pricing (`_price`), `_fly_route`, and `_step_replan`. The
replan trigger becomes "my `zone_seq` changed" instead of "`grid.revision`
changed". Static obstacles are shared by every view: they are terrain, preloaded
before deployment, and they never change during a run.

Implementation: `Grid.view(active_zone_ids)` returns a grid sharing `blocked`,
with its own no-fly mask and neighbour memo, cached by `zone_seq`, with one
`Planner` each. Views with no drone holding them are dropped each tick.

### 3. Ground truth: zones are rules, not walls

Movement is not stopped by a zone a drone does not know: a geofence is a
regulation, not a physical obstacle. A drone that enters an active zone it does
not know commits an **incursion**. Counted:

- `zone_incursions`: entries into an active zone's cell by a drone whose view
  does not contain that zone (one per drone per zone per entry);
- `zone_incursion_ticks`: drone-ticks spent inside such a zone;
- `zone_caught_inside`: a zone activated on a drone's current cell. This is
  unavoidable at any range and is reported apart, never as an incursion.
- `zone_knowledge_lag`: per (drone, zone change), ticks from activation to the
  drone learning it. Only for drones airborne at activation.

A drone that knows a zone never enters it. That is already true of the planner,
and a test will guard it.

**Escape (a defect fix this ADR needs, whatever the gate says).** A* expands
only free neighbours, so a drone more than one cell inside a zone has no legal
first move: its route home fails, and today a returning drone has no fallback
for that. Hand-drawn zones almost never land on a drone. Seeded zones will, and
so will a stale drone learning of the zone it has already strayed into. Fix: a
search that starts inside a known zone may cross that zone's cells, at a high
per-cell cost, so the route takes the shortest way out. Cells of other zones stay
blocked. Ticks spent leaving are counted in `zone_escape_ticks`, separately from
incursions.

### 4. Seeded zone events

`ZoneEventConfig`, off by default (`rate = 0`, nothing drawn):

| Field | Meaning | Proposed default |
|---|---|---|
| `rate` | probability per tick of a new zone | set by the gate (§8) |
| `size_min`, `size_max` | side of a square zone, cells | 8, 20 |
| `duration_min`, `duration_max` | ticks active before it lapses | 300, 800 |
| `lead_ticks` | announced this long before it activates | 0 |

A lapse is a remove event, so it travels the same way. Zones block every layer
(ADR 0016 §6). A zone is never placed over a base or a pad (a base inside a zone
would make every return home an incursion). It may cover an asset; that task then
becomes unreachable for drones that know, which is the existing
"unreachable after map change" path.

Draws come from their own stream, `default_rng([seed, 17])`, so the zone
sequence is identical across policies, ranges and lead times at a given seed (ADR
0007). Off, nothing is drawn and every earlier run reproduces bit for bit.

**Lead time.** An announced zone is in the log at announcement and in every view
that holds it from then on, so drones that know it avoid it before it activates.
Ground truth counts incursions only once it is active. This mirrors real
temporary flight restrictions, which are published in advance for exactly this
reason, and it is the only mitigation in this ADR (see "Decisions for Ekansh").

### 5. Safety and comms

ADR 0013 §7 says nothing safety-critical waits on a link. Geofence knowledge is
the exception, and the ADR has to say so: a drone cannot respect a restriction
it has not heard of. Battery, return threshold, `check_sortie`, recall and wind
remain per-drone with no comms input. The paper states this exception, and §9
measures it.

### 6. Knowledge modes

`ZoneEventConfig.knowledge`: `"oracle"` (every drone always holds the full log,
which is today's model) or `"comms"` (§1). The oracle arm is the control: the
difference between the two is what stale knowledge costs, on the same zone
sequence.

### 7. Message overhead

Each zone change is one event message, counted in `comms_tx["event"]` with the
cost model of ADR 0013 §8. Docking sync is already free there and stays so.

### 8. Gate before the build

As for every layer since ADR 0011: measure first, ask before running. A scratch
script on current code (true-grid planning, logging only), `nominal` and
`anomaly`, comms on at R ∈ {∞, 80, 60, 40, 25}, relay on, 5 seeds, with zone
events injected from the §4 stream by the script (no sim change). Logged:

- **exposure**: share of zone activations at which at least one airborne drone
  is out of ground contact *and* its remaining path crosses the zone, which is
  the upper bound on incursions;
- the distribution of out-of-contact stretch lengths (median, p90), which sets
  the lead times for §9;
- completion and latency against the same runs without zone events, to set
  `rate` so zones bite without wrecking throughput (target: completion within
  3 points of no zones at R = ∞).

**Rule:** if exposure at R = 40 is below 5% of activations, stale knowledge
cannot matter at any plausible range. Record that as a finding ("zone knowledge
never goes stale in a way that matters at this density"), build §1–§3 and §7
only for fidelity, and run no campaign.

### 9. Experiment and pre-registered hypotheses (if the gate passes)

Scenarios `nominal` and `anomaly` with zone events on. Policies `nearest` and
`preempt`. R ∈ {∞, 60, 40} (or the gate's choice), relay on, dropout 0.
Knowledge ∈ {oracle, comms}. Lead ∈ {0, the gate's median stretch, its p90}
under `comms` only. 20 seeds. Trust and reservations off; CBBA refuses comms.
About 2 × 2 × 3 × 4 × 20 = 960 runs. Ask before running.

Thresholds, **proposed, to be confirmed by Ekansh before the campaign**:

- **H0, code path (sanity, must pass):** at R = ∞, `comms` reproduces `oracle`
  bit for bit, and `oracle` has zero incursions at every R.
- **H1, staleness is a real hazard:** at R = 40 and lead 0, `comms` has
  incursions in at least 20% of zone activations, in both scenarios.
- **H2, lead time mitigates:** at R = 40, lead = p90 stretch cuts incursions by
  at least 70% against lead 0.
- **H3, the earlier comms results survive:** at R = 60, completion and anomaly
  response under `comms` are within 3% of `oracle`, so ADR 0013's disclosed
  optimism did not inflate Finding 30.
- **Reported, not pass/fail:** knowledge lag by range, and the extra distance
  spent avoiding zones that have already lapsed (the benign failure mode).

### 10. The fine tier is a separate decision

The plan's second tier is on-demand scan data, pulled once a drone commits to a
site, with round-trip latency and lower scan confidence until it arrives. It
would replace the bid/award stand-in for the third traffic type (ADR 0013 §8).
It touches inspection quality, which trust (ADR 0012) also measures, so it needs
its own ADR and gate. That ADR is written only if this one's campaign finishes
cleanly, and November's paper start takes precedence.

## Alternatives rejected

- **A full per-drone copy of the grid.** 10 drones × 200 × 200 × layers of masks,
  plus a planner and neighbour memo each, for views that are identical almost all
  the time. The sequence-number view (§1) is exact and costs nothing when
  views agree.
- **Zones as physical walls.** That makes an unknown zone impossible to enter,
  which hides exactly the failure this ADR exists to measure.
- **Mitigation by behaviour** (e.g. an out-of-contact drone returns or holds).
  The lost-link return (Finding 29) already sends idle drones home. Making busy
  drones abandon tasks on loss of link would trade completion for safety in a
  way that needs its own study. Lead time is the mitigation real airspace uses.
  Listed for Ekansh below.
- **Manager-drawn zones in the campaign.** Not reproducible across seeds without
  a script. Seeded events give the same sequence to every arm.

## Consequences

- Off by default (`rate = 0`, `knowledge = "oracle"`). Every existing campaign
  reproduces bit for bit; a test checks a sample, as in ADRs 0013–0017.
- The dashboard needs one field: per drone, whether its zone view is stale
  (`DroneFrame.zones_stale`, in `schema.py` and `types.ts` together), shown as a
  marker, plus incursions in the event feed. A demo preset (`demo_zones`) turns
  on comms and zone events.
- The paper's comms section loses a disclosed optimism and gains a safety
  result, or, if the gate fails, a one-line finding that the optimism was
  harmless.
- ADR 0013's "Alternatives rejected" entry on per-drone stale grids gets a
  pointer here.

## Decisions for Ekansh

1. **Thresholds H1–H3** as proposed, or changed. They must be fixed before the
   campaign.
2. **Lead time as the only mitigation**, or also a behavioural arm (a busy drone
   out of contact for more than N ticks returns), at roughly +480 runs and a day.
   Recommendation: lead time only.
3. **Go-ahead for the gate** (§8): a scratch script, about 50 runs, a few minutes
   on 8 workers.

## Outcome (2026-11-02)

The gate failed (Finding 41). Exposure at R = 40 was 2.0–4.9% of zone activations
against a 5% bar. A drone that drops out of contact is back within a median of
8–11 ticks, so a zone change reaches it long before its route enters the zone.

§8 said to build §1–§3 and §7 anyway for fidelity. Ekansh decided against it:
about two days for a model the gate shows to be nearly inert, with the paper and
the dashboard waiting. What stays:

- **Built:** only the §3 escape fix. It is a planner defect independent of
  knowledge, and hand-drawn zones in the demo can trigger it.
- **The paper:** ADR 0013's true-grid planning remains, now with evidence that it
  is harmless at every quoted range (Finding 41), instead of a bare disclosure.
- **Not built:** per-drone views, `ZoneEventConfig`, the incursion metrics, the
  `zones_stale` wire field and `demo_zones`. The gate script
  (`data/runs/scratch_zones/gate.py`) holds the zone stream if this is ever
  reopened. The fine tier (§10) stays Future Work.
