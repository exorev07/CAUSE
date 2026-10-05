# 0007 — Three baselines, with an explicit no-coordination floor

**Status:** accepted · **Date:** 2026-10-05

## Context

The experiment harness (Step 5) exists to produce a results table that a learned
policy must beat. For that table to mean anything, the baselines have to isolate
*different* claims — otherwise "CAUSE works" is untestable, because every
comparison confounds several mechanisms at once.

Before this ADR there were two policies: `FixedFormulaBidPolicy` (the tuned
hand-crafted weights) and `NearestTaskBidPolicy` (proximity only). But both bid
something *meaningful*, so both let the greedy auction sort drones onto sensible
tasks. Comparing them measures the value of the bid formula while silently
assuming the auction itself helps. A reviewer can reasonably ask: how much of
CAUSE's performance is coordination, and how much is just having ten drones?

## Decision

Three baselines, ordered weakest first, each isolating one layer:

| Policy | What it has | What its gap to the next one measures |
|---|---|---|
| `arbitrary` | the auction, no signal in the bid | having ten drones at all |
| `nearest` | + proximity | that the auction's *matching* carries information |
| `fixed` | + info value, battery, priority | that *what* is bid matters |

`ArbitraryBidPolicy` bids a stable hash of `(drone_id, task_id)`. It is the
no-coordination floor: the auction still prevents double-assignment, but its
choice of which drone goes where is uninformative.

The learned policy (Step 7) is added as a fourth column against the same table.

## Why a hash and not an RNG

`BidPolicy` requires implementations be deterministic given a `BidContext`,
because a run must reproduce exactly from its seed. Two reasons the obvious
`rng.random()` is wrong here:

1. It makes reruns of the same seed differ, breaking the reproducibility
   guarantee the whole experiment design rests on.
2. Drawing from `state.rng` advances the shared stream, so every later consumer
   — obstacle scatter, weather, asset placement — shifts. The `arbitrary` runs
   would then happen in a *different world* from the `fixed` runs at the same
   seed, and the comparison would partly measure the worlds.

`hashlib.blake2b` rather than Python's `hash()`: the built-in is salted per
process via `PYTHONHASHSEED`, so it would differ between runs and between
machines. Guarded by `test_arbitrary_hash_is_stable_across_processes`.

## Alternatives rejected

- **Round-robin assignment.** Deterministic and simple, but it accidentally
  produces near-perfect load balance, which would make the Gini metric look
  *better* than the real policies and invite a confusing "the dumb baseline wins
  on fairness" paragraph. It measures something real, just not the floor.
- **A centralized optimal assignment (Hungarian) as an upper bound.** Attractive
  for an optimality-gap number, but it contradicts the decentralization premise
  and needs global state no drone has. Reconsider as a Future Work note.
- **Only two baselines, as before.** Cheaper, but leaves the "is coordination
  doing anything?" question unanswered in exactly the way a reviewer would
  notice.

## Consequences

- Every campaign runs 3 policies instead of 2 — ~50% more compute, which at
  ~3 s/run is irrelevant.
- `arbitrary` is *not* expected to be catastrophically bad. The fleet still
  inspects assets; it just picks badly. Early numbers show completion rate holds
  near 0.95 while mean latency rises from ~46 to ~70 ticks, which is the honest
  result: with 10 drones and a forgiving task-generation threshold, coordination
  buys latency, not throughput. The paper should say that plainly rather than
  pretending the floor is a disaster.
- Scenarios that stress the fleet (`stress`, `sparse_fleet`, `low_battery`)
  exist precisely because the nominal case is too easy to separate the policies.
