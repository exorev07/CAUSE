# CAUSE — Roadmap

> For a quick "where am I and what's next", read `PROGRESS.md` at the repo
> root first. This file is the durable phase plan; that one is scratch.

The live plan. `Initial-Plan.md` is the frozen original design document; where the
two disagree, **this file wins**.

Reviewed weekly. Scope creep shows up here first, as an item quietly moving from
"deferred" to "in progress" out of order.

---

## Status

| | |
|---|---|
| **Current step** | Step 6 closed (2026-10-18): comms and reservations done, 2.5D and CBBA to Future Work (reopened 2026-10-19 as buffer items 12–13). Claim #1 decided (ADR 0015, option C+): the commitment study is the core. **PPO bounded check done 2026-10-18** (Finding 33: matches `energy_switch`; the permitted tuning round was not used). 20-seed reruns done 2026-10-19 (Findings 26/30/32 updated). Preemption dose-response done 2026-10-19 (Finding 35: no bar where it stops paying). Demo batch done 2026-10-19 (maintenance badge, shock demo, record/replay). Buffer 6a done 2026-10-19 (Finding 36: targeted cross-checks 3/5, a follow-up variant to Finding 25). Buffer items 7 (analysis scripts out of scratch), 8 (comms overlay) and 11 (cleanups) done 2026-10-19; 9 removed. Item 12 (2.5D) done 2026-10-20, taken early (ADR 0016, Findings 37–38: layers cut separation events 72% but cost +21–27% latency; the reservation halo cuts 98% for free and is now the default). Item 13 (CBBA) done 2026-10-20, taken early (ADR 0017, Findings 39–40: replanned bundles cut latency 16–24% where the fleet has slack, nothing under saturation; firm tails collapse under saturation). 6b not started. Item 14 (two-tier grid) opened and closed 2026-11-02: gate failed (ADR 0018, Finding 41), only the zone-escape fix built. Remaining dashboard items done 2026-11-03 and checked live. ADR 0019 done 2026-11-03 (Findings 42–44): published commitment strategies as baselines; `preempt_reauction` beats every alternative in all four regimes, confirmed on fresh seeds, and Claim 1 is restated around it. **Next (decided 2026-11-04): Claim 1 hardening, items 15–18 below** (re-auction speed-up, robustness, comms, decommitment cost; **all done 2026-11-07**, Findings 45–48: the two-sided rule holds across the robustness points, bid noise and comms down to R = 40, but only while decommits are cheap: firm wins once a decommit costs ~a quarter of a task's latency, with or without the keep-urgent variant). Item 19 done 2026-11-07 (ADR 0021, Finding 49: preempt beats re-auction exactly where the firm fleet's tasks wait longer than they take to serve, W/S > 1, 22/22 significant signs out of sample; the size is not predicted). **UI redesign done 2026-11-07, taken ahead of item 20** (Ekansh's call): one-row header for run control, manager actions and the shock-recovery card on the map, monochrome chrome so colour only ever means data, a map legend, one line per drone, tasks/events as tabs; layout only, no wire change. It also fixed a bid breakdown that showed for a single frame. Follow-up 2026-11-08: every panel folds (choices persist per browser) and drones glide between frames instead of jumping; reduced motion turns the motion off (`frontend/README.md`). Demo click-through done 2026-11-11 on `CAUSE_PRESET=demo`: region flag, no-fly drawing, shock with and without preempt, bid breakdown, save run and replay (bit-identical at the saved tick). Three bugs fixed: planned routes were drawn from a stale cache (a line through the no-fly zone; frames now carry `path_index`), save/replay failed when Vite fell back to port 5174 (CORS), and the speed button read 1× after a reload. Item 20 done 2026-11-11 (ADR 0022): CAUSE released as a benchmark, a frozen 37-world commitment suite with six reference strategies, a scorer that places each world by its firm W/S, and one command regenerating every citable table; on the suite the two-sided rule beats firm in all 37 worlds. Item 21 done 2026-11-11 (ADR 0023, Finding 51): a cost-aware two-sided rule prices each decommit's hold where it is chosen; it matches the cost-blind rule at k = 0, never loses to firm by more than ~2% at any k (the cost-blind rule loses by up to 450%), and tracks the best of six modes at 13 of 14 points, removing Finding 47's boundary from Claim 1. **Next: the paper**. 6b parked |
| **Last completed** | Systems paper first draft (2026-11-11: the whole project as a system, IEEEtran, kept locally under `docs/paper/systems-paper/`); paper first draft (2026-11-11: all sections, IEEEtran, kept locally under `docs/paper/commitment-paper/`); item 21, cost-aware commitment (2026-11-11, ADR 0023, Finding 51); item 20, benchmark suite v1 (2026-11-11, ADR 0022); before it, the demo click-through (2026-11-11) and the UI redesign (2026-11-07/08) |
| **Mid-term presentation** | 2026-10-06 — progress checkpoint, not a deadline |
| **Semester end** | ~late Nov 2026 |

## Evaluated novelty claims

Locked in ADR 0005; claim #1 amended by ADRs 0009 and 0010. Two claims get
experiments, ablations and dedicated paper sections:

1. **Commitment over scoring** (Step 7): an empirical result (commitment
   decisions matter far more than bid scoring) plus a learned commitment
   policy choosing reserve and preemption from load and energy. ADR 0011.
2. **Trust-aware bidding for drone maintenance** (Step 8)

Active-sensing info-value is implemented and described but not separately
evaluated. Bundle auction and 2.5D altitude are classical components, not novelty
claims.

---

## Phases

| Step | Scope | State |
|---|---|---|
| 1 | `config`, `types`, `grid`, `planner`, `assets` + tests | **done** |
| 2 | `drone`, `bidding/*`, `sim` tick loop, `weather`, `metrics` | **done** |
| 3 | `server` + `/ws`, React + Vite + Leaflet, live map | **done** |
| 4 | Demo scenario tuning, interaction polish (scenario files dropped 2026-10-19: the world comes from the seed and presets) | in progress |
| 5 | Experiment harness + `analyze.py`; baseline results table | **done** |
| 6 | Comms layer **done** (Finding 30); reservations + separation metric **done** (Finding 32); 2.5D altitude and CBBA bundles Future Work, **reopened 2026-10-19** as buffer items 12–13 | done |
| 7 | **Learned commitment policy** — seam, campaign, gym env, PPO (ADRs 0011, 0015) | **done** (Finding 33: matched result) |
| 8 | **Trust-aware bidding** — latent defects, cross-checks, EWMA, alerts (ADR 0012) | **done** (Findings 25, 36; badge 2026-10-19) |
| 9 | Full experiment campaign + paper draft | **first draft done** 2026-11-11; read-through 25–26 Nov. Second, systems paper (whole project) first draft done 2026-11-11 |

**Step 6 scope (decided 2026-10-14).** Neither 2.5D nor CBBA is a novelty
claim (ADR 0005), and about six weeks remain with the paper unwritten, so:

1. **Space-time reservations + collision rate** (est. ~1 day of sessions plus a
   campaign). Completes the evaluation metric list in `Initial-Plan.md`.
   ADR first.
2. **2.5D altitude**, only if (1) goes smoothly (est. 1–2 more days). It needs
   reservations to mean anything: without conflicts there is nothing for a
   second layer to resolve. Touches the planner (vertical edges,
   `drain_climb`), layered no-fly zones, the climb/wait/detour choice, level
   approach for inspection, and the dashboard (schema change, frontend).
3. **CBBA bundles → Future Work** (est. 3–4 days, highest risk). Bundle
   construction, a sortie floor over whole bundles, and commitment semantics
   for bundles. Consensus would add little here, because comms deliver
   within a component instantly (ADR 0013), so in-component consensus is
   already exact. Greedy stays the auction (ADR 0001).

Budget half a day plus a rerun per layer for an operational defect: every
layer so far has surfaced one (Findings 12, 19, 29).

Step 5 deliberately precedes Step 7: having a real baseline results table before
RL work starts is what de-risks the paper. It was taken out of order ahead of
Step 4 for that reason — Step 4 is demo polish, which does not block anything.

**Step 5 landed with three baselines, not two** (ADR 0007): `arbitrary` is a
no-coordination floor, so the table can separate "coordination helps" from
"a good bid formula helps". See `docs/experiments.md` for how to run a campaign.

### First campaign result (2026-10-05) — blocks Step 7

240 runs in `data/runs/baselines/`; full write-up in `docs/paper/notes.md`.

- **Coordination is worth ~55% of latency**, and under saturation it is worth
  throughput: `arbitrary` completion collapses to 0.70 vs 0.98. Strong claim.
- **`fixed` does not beat `nearest`** on any scenario. The battery term
  contributes -0.003 against an info_value term of 0.35-1.0, so the formula
  degenerates to approximately `-path_cost`, which *is* `nearest`.
- **`low_battery` is not a valid scenario** — identical task metrics to
  nominal, because min battery across the whole campaign was 65% against a
  20% floor. Energy never binds.

**This blocked Step 7.** Training an RL policy to beat a degenerate baseline
proves nothing.

### Unblocked (2026-10-07)

300 runs in `data/runs/baselines_v2/`; Findings 5-9 in `docs/paper/notes.md`.

- Fixed a recall loop in the safety floor (sortie-feasibility predicate) and
  replaced `low_battery` with `energy_scarce`, where energy really binds.
- Re-tuning the battery term did **not** separate `fixed` from `nearest`. The
  cause was the environment: every auto task is born at info_value ~0.35, so
  value carries no signal and route cost decides everything.
- **Seeded anomalies (ADR 0008) separate them.** In the `anomaly` scenario
  `fixed` answers anomalies 13-15% faster than `nearest` (p < 0.005) at a 2.5%
  routine-latency cost. That trade-off is what Step 7 is measured on: a learned
  policy should keep the anomaly speed without the routine cost.

### RL action space chosen (2026-10-08)

Test 2 (Findings 10–11): repositioning idle drones cuts risk 2.4% with spare
energy and costs 9.4% completion when energy is scarce, and no simple gate
fixes it, because the battery is spent before stress is visible. **ADR 0009**
makes idle behaviour the learned policy's primary action.

### Claim #1 re-scoped (2026-10-10)

The stranding defect (Finding 12) had inflated test 2, and no harder world gave
the idle decision more than ~4% risk (Finding 13). **ADR 0010** moves the
learned policy to the urgent-vs-routine bidding trade-off (Finding 9) and makes
idle behaviour secondary. The `IdlePolicy` seam, `HOLD`/`ANTICIPATE` and the
risk metric are built and kept.

### Claim #1 re-scoped again (2026-10-11)

The ADR 0010 gate found `urgency(1)`, a one-line rule, already solves the
scoring trade-off (Finding 14). A ceiling test then found the headroom in
*commitment*: preemption cuts anomaly response ~30% under load, and holding a
drone in reserve helps ~10% when energy is scarce but hurts under load
(Findings 15–17). **ADR 0011** makes a learned commitment policy claim #1.

Work order for Step 7:

1. ~~`IdlePolicy` seam, `HOLD`/`ANTICIPATE`, risk metric~~ (2026-10-10).
2. ~~Headroom gate and ceiling tests~~ (Findings 14–17, 2026-10-10/11).
3. ~~`CommitmentPolicy` seam, `urgency` bidding, preempt / reserve / energy
   switch baselines~~ (2026-10-11).
4. ~~Citable commitment campaign~~ (`data/runs/commitment/`, Finding 18): preemption
   −31% / −27% anomaly response under load, reserve −14% when energy is scarce;
   `energy_switch` leaves only ~3–5% for a learned policy.
4b. ~~Explain the reserve mechanism~~: charging churn, a defect (Finding 19).
   Fixed in the sim (`min_battery_to_leave_charger`); citable campaigns are now
   `baselines_v4/` and `commitment_v2/` (Finding 20). The reserve keeps only
   ~5% latency when energy is scarce, so the learnable headroom is ~3–5%.
4c. ~~Robustness of the core result~~ (Finding 21): preemption −26–33% anomaly
   response under every factor tried.
5. **Decided 2026-10-18 (ADR 0015, option C+):** the study is claim #1's core;
   PPO is one bounded check (gym env over the commitment action, 3 working days,
   hard stop 2026-10-21), reported whatever the outcome.
6. ~~PPO bounded check~~ (2026-10-18, a day early, finished inside the box):
   env, gates, pre-registration, two 800k-step seeds, 1 000-run campaign
   (`data/runs/ppo_commitment*/`). **Matches `energy_switch`** on the
   mixed-regime average (+0.29% / −0.53%, n.s.); weaker at the fleet-size
   edge. The one permitted tuning round was deliberately not used
   (Finding 33).

## Buffer plan (decided 2026-10-18, ~10 working days)

Time left over after the 20-seed reruns and the paper skeleton, which still come
first. Ranked by what each does for the paper and the viva. Nothing here reopens
a Future Work decision (2.5D, CBBA bundles, PPO tuning, two-tier grid stay
out). Every layer so far surfaced an operational defect (Findings 12, 19, 29),
so about 1.5 days of slack is part of the plan, not a margin on top of it.

| # | Item | Why | Est. | State |
|---|---|---|---|---|
| 1 | **Optimal-assignment reference**: `auction.resolver = "optimal"` (Hungarian), campaign `configs/optimal.yaml` | The likeliest reviewer question ("is greedy just a weak auction?"). Finding 15's Hungarian row is scratch, so not citable yet. Also checks that preemption's gain is not an artefact of greedy | 1 d | **done** (Finding 34: optimal adds nothing; preemption holds on both) |
| 2 | **Maintenance badge** on the dashboard | Step 8's last open item; makes claim #2 visible | 0.5 d | **done** (2026-10-19; `CAUSE_PRESET=demo` makes it fire live) |
| 3 | **Shock demo**: one-click regional shock, preemption on/off toggle, live recovery chart | Claim #1 shown live, not only in a table | 2 d | **done** (2026-10-19; an anomaly shock, since only anomalies are urgent) |
| 4 | **Record / replay** a run in the dashboard | A run is reproducible from (seed, command log), so replay is cheap; insurance against a live demo failing | 1 d | **done** (2026-10-19; replay verified exact by test) |
| 5 | **Preemption dose-response**: sweep how much more urgent a task must be before preempting pays | Turns "preemption works everywhere" into a figure showing where it stops paying | 1–2 d | **done** (Finding 35: the gain scales with the share eligible, the cost is flat; it never stops paying) |
| 6a | *Either:* **trust with targeted cross-checks** (only drones whose trust is still uncertain) | Trust failed its pre-registered cost threshold (Finding 25). Reported as a follow-up variant, never as a replacement for the pre-registered result | 2–3 d | **done 2026-10-19** (Finding 36: 3/5, oracle 5/5) |
| 6b | *Or:* **real assets from OpenStreetMap** (power lines and substations near Raipur) | Realism for figures and the demo; no new claim | 1–2 d | parked 2026-11-02 (re-added 2026-10-19) |
| 7 | **Citable analysis scripts out of scratch**: move the trust analyses (Findings 24, 25, 36) and any other citable script from gitignored `data/runs/scratch_*` into `experiments/` | A fresh clone cannot regenerate those findings' numbers today, against the rule below | 0.5 d | **done** 2026-10-19 (`trust_readings.py`, `trust_targeted.py`, `reservations.py`, `resolver_count.py`) |
| 8 | **Comms overlay** on the dashboard: range circles at the bases, drones out of contact greyed out (`in_contact` per drone, schema + `types.ts` together) | Claim-adjacent result (Finding 30) visible live | 0.5–1 d | **done** 2026-10-19 (`CAUSE_PRESET=demo_comms`) |
| 10 | *Lowest value:* the selected drone's reserved cells and separation-event markers (ADR 0014) | Makes Finding 32 visible; nothing depends on it | 0.5 d | optional |
| 11 | Small cleanups: delete `frontend/public/icons.svg`, a stub note for the missing ADR 0004, stale status rows | Tidiness | < 0.5 h | **done** 2026-10-19 |
| 12 | **2.5D altitude** (reopened 2026-10-19): vertical edges in `Grid.neighbors()`, `drain_climb`, layered no-fly zones, climb / wait / detour, level approach for inspection, schema + dashboard. ADR first; a campaign against Finding 32's one-cell residue (ask before running) | Finding 32's separation residue is drones one cell apart, which a second layer can separate | 1–2 d + 0.5 d defect slack | **done** 2026-10-20 (taken ahead of 6b): ADR 0016, gate Finding 37, campaign Finding 38. Altitude cuts events 72% but costs +21–27% latency (H2 fails); the reservation halo cuts 98% for free. Altitude off by default, kept for the demo |
| 13 | **CBBA task bundles** (reopened 2026-10-19): bundle construction on `Drone.bundle`, a sortie floor over whole bundles, commitment semantics for bundles. ADR first; compared against greedy, which stays the auction under study (ADR 0001). Campaign asked first | The "why not CBBA?" reviewer question, answered with data | 3–4 d + 0.5 d defect slack, highest risk | **done** 2026-10-20 (taken ahead of 6b): ADR 0017, gate Finding 39 (`C` 10.7% in unsaturated worlds, ~2% in `anomaly`), campaign Finding 40: replanned bundles cut latency 16–24% and distance a third with slack, nothing under saturation (H1–H3 pass); H4 fails; firm tails collapse under saturation (exploratory). Off by default |
| 14 | **Two-tier grid knowledge** (opened 2026-11-02, was Future Work under ADR 0005): coarse tier first (each drone plans on its last-known no-fly zones; zone changes travel as comms events, docking syncs), fine-resolution scan pulls only if the coarse tier lands cleanly. ADR first; gate and campaign asked first | The last unbuilt `Initial-Plan.md` feature; answers "what does a drone that missed a new zone do?" | coarse 2–3 d; full 6–8 d | **closed 2026-11-02**: gate failed (Finding 41); only the zone-escape fix built (ADR 0018 Outcome) |

Order, revised 2026-10-18 after item 1: the 20-seed reruns → 5 → paper
skeleton → 2, 3, 4 together as one demo batch → 6a or 6b. Items 5 and 6a are
campaigns: ask before running them.

Revised 2026-10-19: the paper skeleton moves to the first week of November with the
draft, so the demo batch (2, 3, 4) went first and is done; 6a (not 6b) is next.

Revised again 2026-10-19: 6a finished in a day, leaving ~11 days before the
paper. 6b is back in, followed by items 7–11 (item 9, scripted demo scenarios, removed
2026-10-19 by Ekansh) (none needs a campaign; 6b may need
a re-run of the baselines on the new assets, and that is asked first). 2.5D and
CBBA stay Future Work unless Ekansh reopens them.

**Reopened 2026-10-19 (Ekansh):** 2.5D and CBBA are back as items 12 and 13,
after the cleanup and items 6b–10 (9 removed). Together the list is ~8–12 days against ~11
available, so CBBA, the riskiest, goes last and is the one to cut if the paper's
November start is at risk. Neither is a novelty claim (ADR 0005).

## Open follow-ups after item 21 (not scheduled; paper first)

Each is small and none is needed for the paper; list them in its Future Work instead of
building them unless a reviewer asks.

- **Misestimated k.** `preempt_reauction_cost` is told the true decommit cost. Sweep the
  assumed k against the true one (e.g. ×0.5 / ×2) to show how sensitive it is. ~1 h of runs.
- **Cost-aware rule on the benchmark.** Score it on `benchmark_v1` as a seventh strategy
  (all k = 0, so expected ≈ `preempt_reauction`; the oracle check says the headroom is ≤ 0.2%).
  Never edit `suite_v1.yaml`; a new strategy is scored on the frozen worlds as they are.
- **Under range-limited comms.** Allowed but untested; `_soonest_free` reads every drone's
  state, which a ground station out of contact would not have.
- **With a reserve.** H12e's one miss is `preempt_reserve` at `anomaly_spare` k = 80; a
  cost-aware rule with one held-back drone might close it.
- **6b, real OpenStreetMap assets near Raipur** (parked): realism for the paper's setting,
  changes no result.

## Deferred items → the seam that supports them

Nothing here should be built early. Each already has a seam, so landing it later
is additive rather than a refactor.

| Deferred | Seam | Target |
|---|---|---|
| Learned commitment policy | `CommitmentPolicy` (built, ADR 0011) | Step 7 |
| Learned idle behaviour (secondary) | `IdlePolicy` (built, ADR 0009) | Step 7 |
| Trust scores | `trust.py` (built, ADR 0012); `TrustConfig` off by default | Step 8 |
| Comms range / dropout | `comms.py` + `Simulation._step_comms` | **done** (ADR 0013) |
| Space-time reservations | `ReservationTable`, `PathPlanner.plan_timed` (ADR 0014) | **done** (Finding 32) |
| 2.5D altitude | vertical-edge branch in `Grid.neighbors()` | buffer item 12 (reopened 2026-10-19; was Future Work from 2026-10-18) |
| Task bundles (CBBA) | `Drone.bundle` | buffer item 13 (reopened 2026-10-19; was Future Work from 2026-10-14) |
| Bid explainability panel | `Bid.components` | **done in Step 3** |
| Maintenance alerts | built (ADR 0012); dashboard badge still to do (frontend) | Step 8 |
| Two-tier coarse/fine grid knowledge | `Simulation._step_comms`, per-drone views (ADR 0013) | buffer item 14 (opened 2026-11-02; was Future Work under ADR 0005) |

## Claim 1 hardening (decided 2026-11-04) — **done 2026-11-07** (15–18)

ADR 0019 changed Claim 1 to "commitment dominates scoring; the best rule is two-sided"
(`preempt_reauction`, Findings 43–44). That rests on four regimes (`anomaly`, `anomaly_spare`,
`anomaly_sparse`, `anomaly_scarce`) with full comms. These four items close the gaps a
reviewer would find first. Backend only; the frontend redesign waits until after them
(Ekansh, 2026-11-04). Order: **15 → 16 → 17 → 18**, ~4 days. Each experiment gets its
hypotheses written (ADR or config header) before its runs, as in ADR 0019. Campaigns over
~10 min are mentioned to Ekansh before starting (he shares the machine).

| # | Item | Why | Est. | State |
|---|---|---|---|---|
| 15 | **Speed up re-auction.** It runs ~8x slower than firm in saturated worlds: every completion reopens every unstarted assignment and re-prices it. Profile first (`_step_reauction`, `_settle_reauction`, the auction and `_price` in `sim.py`); likely wins are skipping re-planning when a drone wins its own task back and reusing paths and bids already computed this tick. **Must be a pure speed-up:** summaries bit-identical on fixed seeds (pop `run_id` before comparing), as the 2026-10-18 speed-ups were verified | Items 16–18 all run re-auction heavily, mostly in the saturated `anomaly` base world; a cheap rule is also a better paper sentence | 0.5 d | **done 2026-11-07.** Profile: 98% of a saturated re-auction run was A* inside `_price`, because released drones are mid-flight and miss the route memo. Fix: lazy greedy pricing (`auction.resolve_lazy`): each pair is first scored on the octile lower bound of its route, A* runs only where that bound could still win or be a runner-up. Exact by construction and verified: 72 runs (all 4 ADR 0019 regimes × 5 commitment modes × 2 seeds, plus comms, layers+reservations, halo, trust cross-checks, energy-scarce, shock, all 4 bid policies) byte-identical in summary and every output file. Saturated re-auction ~80–90 s → ~6 s per 2000 ticks (~14x); firm runs 2–10x faster too; `arbitrary` (not route-monotone) unchanged |
| 16 | **Robustness of `preempt_reauction`.** Re-run `configs/robustness.yaml`'s seven factors (anomaly rate 0.005/0.02, spike low/high, fleet 5/15, load 80; all one-factor changes of `anomaly`) with `urgency+preempt_reauction`, `urgency+reauction`, `urgency+preempt`, `urgency`, 20 seeds. Pre-register: it beats `preempt` and firm on the composite at every point; check drone-state shares and grounding before trusting any regime effect | Finding 21 showed preemption's gain holds across these factors; the new headline rule has only been tested in four regimes. `fleet_15` is where PPO lost (Finding 33). **Added 2026-11-04 (literature, Matarić et al. 2003):** an eighth factor, **bid noise** (Gaussian noise on each drone's distance estimate, drawn from a blake2b hash of seed/drone/task/tick as the `arbitrary` baseline does, never from `state.rng`, ADR 0007), at two levels. Matarić found commitment beats opportunism once noise is high; a reviewer will ask whether the two-sided rule survives noisy bids | 1 d (mostly compute, ~30–40 min on 8 workers after item 15) | **done 2026-11-07** (Finding 45): `preempt_reauction` beats `preempt` and firm at all 7 points (H6a/H6b pass) and firm under σ = 0.1 / 0.3 bid noise (H7a); noise triples churn (H7b) but does not erode the gain (H7c fails: Matarić's direction not seen up to σ = 0.3). H6c fails at fleet_15 only: idle share +9 pts from faster service, no grounding, judged not a defect. Config `robustness_pr.yaml`, readout `experiments/robust.py`, runs `data/runs/robustness_pr/` |
| 17 | **Re-auction under range-limited comms.** Today `reauction`, `opportunism` and `preempt_reauction` refuse comms (`_GROUND_ONLY_COMMITMENT`, ADR 0019 §"Comms"). Re-auction inside each connected component (the comms layer already computes them, ADR 0013): a completion reopens only assignments that drones in the same component can hear, with the relay rules of ADR 0013. **New ADR (0020) first**: who learns of a completion, what happens to a task held by a drone that drops out of contact mid re-auction, and the gate. Then a campaign over Finding 30's comms ranges | Claim 1 says "across regimes" and comms is one; without this the claim must be cut to full comms. Finding 30 found preemption's gain grows as comms degrade, so whether re-auction keeps up is a real question | 1–2 d | **done 2026-11-07** (ADR 0020, Finding 46): re-auction runs per comms component (a completion is heard by the finishing drone's component; out-of-contact releases stay local until a sync; handovers carry a supersede note). Gate: reach 96–98 / 77–84 / 29–41 / 12–13% at R = 80/60/40/25. H8a–H8c pass (beats firm and `preempt` at every R ≥ 40, keeps 0.91–0.95× of its gain at R = 60); H8d fails on `anomaly_spare` shares, the known moving → idle shift of Finding 43, not a defect. At R = 25 re-auction alone loses to `preempt` (+13%) while the two-sided rule ties it. Config `comms_pr.yaml`, readout `experiments/comms_pr.py`, runs `data/runs/comms_pr/` |
| 18 | **Decommitment cost sweep.** Today a decommit only loses the flying already done (`wasted_distance`). Add one knob (e.g. `commitment.decommit_cost_ticks`: a drone that drops a task waits k ticks before moving, standing for re-planning and re-clearance) applied to every decommit: preempt, a lost re-auction, a switch. **Not** charged when a drone wins its own task back (no real switch). Sweep k, e.g. {0, 5, 10, 20, 40, 80}, for firm, `preempt`, `reauction`, `preempt_reauction`; find where firm starts winning | Sandholm & Lesser's leveled commitment (review §2) is the paper's framing: this measures where on that spectrum a fleet should sit as decommitment gets expensive. One figure, the crossover point. **Added 2026-11-04 (literature, Pinhey 2014 thesis Ch. 5):** include `preempt_reserve` in the sweep and pre-register Pinhey's result as a prediction: as k rises, preemption's gain falls and the reserve's rises, crossing at some k. Seeing it would replicate a medical-domain finding in a UAV fleet | 1 d | **done 2026-11-07** (Finding 47): k = ticks a decommitted drone holds (`commitment.decommit_cost_ticks`, off at 0, byte-identical). Firm wins from k = 20 (`anomaly`) / 40 (`anomaly_spare`), about a quarter of a task's latency in both. The two-sided rule is the most fragile: re-auction reopens the urgent claims preemption just made, a churn loop once holds cost time (realloc/task 0.39 → 5.9). H9a/b/d/e pass, H9c fails only because preempt never beats firm with slack. Pinhey's crossing replicates in direction (reserve beats preempt at k ≥ 80) but only where firm beats both. Config `decommit_cost.yaml`, readout `experiments/decommit.py`, runs `data/runs/decommit_cost/`. Follow-up done the same day (Finding 48, `preempt_reauction_keep`, `data/runs/decommit_keep/`): keeping urgent claims out of re-auction ends the loop (churn flat in k) but costs ~7% at k = 0 and leaves the crossover unchanged, so the boundary is a property of the cost, not the loop |

### Novelty upgrades, after 15–18 (decided 2026-11-04) — **done 2026-11-11** (19, 20)

The mechanisms all exist in prior work (review §0), so novelty has to come from explaining the
result, showing it generalises, and leaving something reusable. Order: **19 → 20**; 21 is kept
for the journal version.

| # | Item | Why | Est. | State |
|---|---|---|---|---|
| 19 | **Predict the regime map.** Hypothesis: fleet utilisation (busy share of drone time, or arrival rate × mean service time / fleet size) predicts which one-sided rule wins and by how much: preemption under saturation, re-auction with slack (Findings 43–44). Fit a simple model, e.g. a multi-server queue with preemptive priority for urgent work (closed forms exist for M/M/c), on the four ADR 0019 regimes, then test its predictions **out of sample** on item 16's robustness points and item 18's cost sweep. **Scratch gate first** (2 seeds, not citable): does utilisation alone order the regimes? Pre-register the fit criterion (e.g. predicted vs measured sign of the preempt−reauction gap at every point) in an ADR before the citable check | Turns "we measured where each rule wins" into "here is a rule of thumb that says where, without a simulator", the strongest novelty gain open. If the model fails, it is a short negative result | 2–3 d | **done 2026-11-07** (ADR 0021, Finding 49): the scratch gate rejected busy share (saturates) and M/M/c (2–9× off); the predictor is the firm fleet's queueing delay W/S, threshold fixed at 1. Out of sample it gets the sign of preempt vs re-auction right at 22/22 significant points (14 fresh, 13 held out; H11a/H11c pass); ties sit at W/S 0.97–1.44. The size is not predicted (H11b fails on the new inspection-time axis), the two-sided rule's edge over re-auction grows smoothly with W/S rather than starting at 1 (H11d fails in its favour), H11e fails on the known moving → idle shift. Config `regime_map.yaml`, readout `experiments/regime.py`, runs `data/runs/regime_map/` |
| 20 | **Release CAUSE as a benchmark.** A named, frozen scenario suite (the ADR 0019 regimes, the robustness points, the comms ranges); every published commitment strategy as a baseline (firm, `opportunism`, `reauction`, `preempt`, `preempt_reauction`, CBBA); one command that regenerates every paper table from `data/runs/`; a README section on adding a strategy through `CommitmentPolicy`. **Added 2026-11-07 (item 19):** include the `regime_map` points in the suite, and have every scenario report its firm W/S (Finding 49), so a new strategy's results can be placed on the regime axis. Also `docs/paper/experiments.md` (experiment → config → runs → finding → figure), already owed | A reusable artifact is a contribution line reviewers count, and the repo is already public (MIT) | 1 d | **done 2026-11-11** (ADR 0022): `experiments/benchmark/suite_v1.yaml` freezes 37 worlds in four groups (regimes, robustness + noise, comms, regime map), each pinned by a config SHA-256 that a test checks; `experiments/benchmark.py` (`check` / `import` / `run` / `verify` / `score`) runs and scores six reference strategies against firm with ADR 0019's composite and reports each world's firm W/S. 3040 reference runs reused from the item 16/17/19 and ADR 0019 campaigns by exact config match (sample re-simulated byte-identical), 1000 new (opportunism, CBBA). On it `preempt_reauction` beats firm in all 37 worlds; every other strategy ties firm somewhere, CBBA loses once (`fleet_5`). `experiments/reproduce.py` regenerates every citable readout from `data/runs/` in one command; README has the add-a-strategy section. Runs `data/runs/benchmark_v1/` |
| 21 | **Cost-aware two-sided commitment.** Price each decommit's hold where it is chosen (preempt only if the pulled drone, hold included, beats the soonest busy drone; re-auction bids carry the holds they cause), so one rule follows the best mode along Finding 47's cost axis. Added 2026-11-11 after an oracle check on `benchmark_v1` showed switching between existing rules gains ≤ 0.2% | Turns Claim 1's stated boundary into a design result | 1 d | **done 2026-11-11** (ADR 0023, Finding 51): `preempt_reauction_cost`; scratch gate passed, 280-run campaign pre-registered (H12a–f): 4/6 pass, H12b and H12e miss at one point each (a tie with firm at `anomaly` k = 20; +3.5% behind `preempt_reserve` at `anomaly_spare` k = 80). Never above +2.2% vs firm. Runs `data/runs/decommit_priced/` |
| 21 | *Journal version only:* **the same factorial in a second domain**, e.g. a Pinhey-style patient–doctor allocation with no space or energy. If the two-sided rule wins there too, Claim 1 is a finding about commitment, not about UAVs. **Added 2026-11-07 (ADR 0021 §5):** with it, a config-only predictor of W/S from a finite-source (machine-repair) queue, so the regime rule needs no firm run, and a check whether W/S also places the decommitment-cost crossover (Finding 47) | Generality; too much for a 6-page paper | ~3 d | deferred |

Also worth one check before writing (research, not code): whether pre-registered hypotheses and a
published defect audit are rare in multi-robot allocation papers. If they are, the methodology
paragraph can say so; not before.

Optional after these, only if time is left: 6b (real OSM assets, still parked).

## Paper deliverables tracked alongside code

- `docs/paper/notes.md` — claims, reviewer objections, every cited number with its `run_id`
- `docs/paper/literature-review.md` — citation notes + "how CAUSE differs" per cluster (done 2026-11-03; the planned `related-work.md`)
- `docs/paper/venues.md` — where to submit, deadlines (done 2026-11-03)
- `docs/paper/experiments.md` — experiment ID → config → run_ids → finding → figure (done 2026-11-11; its code twin is the registry in `experiments/reproduce.py`)

**The rule:** no number enters the paper unless it traces to a `data/runs/<id>/`
directory. Figures are generated by `analyze.py`, never drawn by hand, so a rerun
regenerates the paper.
