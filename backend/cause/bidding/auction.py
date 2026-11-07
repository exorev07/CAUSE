"""Single-round sealed-bid auction with greedy conflict resolution.

Greedy is the auction under study (ADR 0001) and baseline #2's mechanism, so it
ships permanently. Two alternatives sit beside it, both off by default:
`resolve_optimal` (Hungarian, a reference, Finding 34) and `resolve_bundles`
(CBBA's converged allocation, ADR 0017).

The ordering inside `collect_bids` is the architecturally important part:

    SafetyFloor.allows()  ->  planner.plan()  ->  policy.score()

Floor first, so a policy is never consulted about a forbidden bid. Planner second,
so route cost is real before it is scored -- and because A* is the expensive part,
skipping it for floor-rejected candidates is also the fast path.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np

from ..types import Award, Bid


def _rank(bids: Iterable[Bid]) -> list[Bid]:
    """Feasible bids, best first. Ties on (task_id, drone_id), for reproducibility."""
    return sorted(
        (b for b in bids if b.feasible),
        key=lambda b: (-b.value, b.task_id, b.drone_id),
    )


def _runners_up(ranked: list[Bid]) -> dict[str, Bid]:
    """The genuine second-highest bidder per task -- the explainability panel's
    "who else wanted this". Taken from the ranking, whoever ends up winning."""
    runner_up: dict[str, Bid] = {}
    best: dict[str, Bid] = {}
    for bid in ranked:
        if bid.task_id not in best:
            best[bid.task_id] = bid
        elif bid.task_id not in runner_up:
            runner_up[bid.task_id] = bid
    return runner_up


def _award(bid: Bid, runner_up: dict[str, Bid]) -> Award:
    second = runner_up.get(bid.task_id)
    if second is not None and second.drone_id == bid.drone_id:
        second = None  # optimal can award a task to its runner-up; never name the winner
    return Award(
        task_id=bid.task_id,
        drone_id=bid.drone_id,
        value=bid.value,
        components=bid.components,
        runner_up_drone_id=second.drone_id if second else None,
        runner_up_value=second.value if second else None,
    )


def resolve(bids: Iterable[Bid]) -> list[Award]:
    """Greedy winner determination: highest bid wins, one task per drone.

    Not globally optimal -- a Hungarian assignment would do better. That is the
    intended behaviour: this models a decentralized market where agents commit
    greedily, which is the system under study, not a solver to be perfected.

    Ties break on (task_id, drone_id) so a run reproduces exactly from its seed.
    """
    ranked = _rank(bids)
    runner_up = _runners_up(ranked)

    awards: list[Award] = []
    claimed_drones: set[str] = set()
    claimed_tasks: set[str] = set()

    for bid in ranked:
        if bid.drone_id in claimed_drones or bid.task_id in claimed_tasks:
            continue
        claimed_drones.add(bid.drone_id)
        claimed_tasks.add(bid.task_id)
        awards.append(_award(bid, runner_up))

    return awards


@dataclass(frozen=True)
class Candidate:
    """A (drone, task) pair the floor admitted, priced only as far as an upper bound.

    `bound` must be at least the value `evaluate` would return for it (the
    policy scored on the octile lower bound of the route, `Simulation._bound`).
    """

    bound: float
    task_id: str
    drone_id: str
    handle: Any = None


def resolve_lazy(
    candidates: Iterable[Candidate], evaluate: Callable[[Candidate], Bid | None]
) -> tuple[list[Award], list[Bid]]:
    """`resolve` without pricing bids that cannot change its answer (roadmap item 15).

    Exactly `resolve(all bids)`, awards, order and runner-ups included, while
    calling `evaluate` (A*, then the policy) only on candidates that might win
    or be a winner's runner-up. A re-auction re-prices every released drone
    against every open task, most of which it could never win, and A* was 98%
    of a saturated re-auction run.

    Why it is exact: one heap holds bounds and exact bids under `_rank`'s key,
    and a bound is never below the bid it stands for, so an exact bid reaches
    the top only after every bid ranked above it has been priced and popped.
    The exact bids therefore come out in `_rank` order. An entry is dropped
    unpriced only once it can neither be awarded (its drone or task is taken)
    nor be its task's first or second bid while that task can still be awarded;
    claims only grow, so a dropped entry could never have mattered later.

    Returns the awards and every bid priced, for callers that count bidders.
    """
    heap: list[tuple[float, str, str, bool, Any]] = []
    pending: dict[str, set[str]] = {}  # drone -> tasks it still has an entry for
    live: dict[str, int] = {}  # task -> entries from drones not yet claimed
    for c in candidates:
        if c.bound == -np.inf:
            continue  # the bid could only be -inf, which no auction keeps
        bound = np.inf if c.bound != c.bound else c.bound  # NaN: price it first
        heap.append((-bound, c.task_id, c.drone_id, False, c))
        pending.setdefault(c.drone_id, set()).add(c.task_id)
        live[c.task_id] = live.get(c.task_id, 0) + 1
    heapq.heapify(heap)

    claimed_drones: set[str] = set()
    claimed_tasks: set[str] = set()
    seen: dict[str, int] = {}  # task -> exact bids popped, up to its runner-up
    runner_up: dict[str, Bid] = {}
    won: list[Bid] = []
    priced: list[Bid] = []

    while heap:
        _, task_id, drone_id, exact, item = heapq.heappop(heap)
        drone_free = drone_id not in claimed_drones
        pending[drone_id].discard(task_id)
        if drone_free:
            live[task_id] -= 1
        task_free = task_id not in claimed_tasks
        if not (drone_free and task_free) and (
            seen.get(task_id, 0) >= 2 or (task_free and live[task_id] == 0)
        ):
            continue

        if not exact:
            bid = evaluate(item)
            if bid is None or not bid.feasible:
                continue
            if bid.value > item.bound:
                # Not a tolerance question: one such bid breaks the ranking.
                raise ValueError(f"bid {bid.value!r} above its bound {item.bound!r}")
            priced.append(bid)
            heapq.heappush(heap, (-bid.value, task_id, drone_id, True, bid))
            pending[drone_id].add(task_id)
            if drone_free:
                live[task_id] += 1
            continue

        count = seen.get(task_id, 0) + 1
        seen[task_id] = count
        if count == 2:
            runner_up[task_id] = item
        if drone_free and task_free:
            claimed_drones.add(drone_id)
            claimed_tasks.add(task_id)
            won.append(item)
            for other in pending[drone_id]:
                live[other] -= 1

    return [_award(bid, runner_up) for bid in won], priced


def resolve_optimal(bids: Iterable[Bid]) -> list[Award]:
    """Hungarian winner determination: the matching with the highest total bid value.

    A reference, not the system under study (ADR 0001): it bounds how much any
    smarter winner determination could add to the *same* bids, so a gap between
    greedy and this is a cost of greedy commitment, and no gap means the
    allocation mechanism is not the bottleneck.

    Bids are shifted so every feasible one is worth strictly more than none.
    That makes the result a maximal matching, as greedy's always is: no free
    drone is left beside a free task it bid on. The shift also rewards each
    extra award by a constant, so where bids are sparse it may trade a little
    raw value for one more drone in the air; where every drone bids on every
    task (the common case here) all maximal matchings are the same size and
    this is exactly the max-value matching.

    Awards come out in ranked order, so `_assign` sees them in the same order
    greedy would hand them over.
    """
    # Imported here so the core sim never needs scipy (an `experiments` extra).
    from scipy.optimize import linear_sum_assignment

    # The sim never passes a non-finite bid, but one would poison the cost matrix.
    ranked = [b for b in _rank(bids) if np.isfinite(b.value)]
    if not ranked:
        return []
    runner_up = _runners_up(ranked)

    drones = sorted({b.drone_id for b in ranked})
    tasks = sorted({b.task_id for b in ranked})
    row = {d: i for i, d in enumerate(drones)}
    col = {t: j for j, t in enumerate(tasks)}

    # One bid per (drone, task) in practice; keep the first-ranked if not.
    chosen: dict[tuple[int, int], Bid] = {}
    for b in ranked:
        chosen.setdefault((row[b.drone_id], col[b.task_id]), b)

    lowest = ranked[-1].value
    gain = np.zeros((len(drones), len(tasks)))  # 0 = no bid: never better than a real one
    for (i, j), b in chosen.items():
        gain[i, j] = b.value - lowest + 1.0

    rows, cols = linear_sum_assignment(gain, maximize=True)
    # By identity: a Bid carries a dict, so it is not hashable.
    picked = {
        id(chosen[(i, j)]) for i, j in zip(rows, cols, strict=True) if (i, j) in chosen
    }
    return [_award(b, runner_up) for b in ranked if id(b) in picked]


RESOLVERS: dict[str, Callable[[Iterable[Bid]], list[Award]]] = {
    "greedy": resolve,
    "optimal": resolve_optimal,
}

# Resolvers that build bundles (ADR 0017). Not in RESOLVERS: they need to re-price
# a drone after each award, so they take callbacks into the simulation, not a bid
# list. "cbba" rebuilds unstarted tails every tick; "cbba_firm" holds them.
BUNDLE_RESOLVERS = frozenset({"cbba", "cbba_firm"})


def _key(bid: Bid) -> tuple[float, str, str]:
    """The ranking `_rank` sorts by: best value first, ties on (task_id, drone_id)."""
    return (-bid.value, bid.task_id, bid.drone_id)


def resolve_bundles(
    drones: list[str],
    held: dict[str, int],
    tasks: list[str],
    price: Callable[[str, str], Bid | None],
    extend: Callable[[Bid], None],
    bundle_max: int,
) -> list[Award]:
    """Sequential greedy over bundles: CBBA's converged allocation (ADR 0017 §1).

    Each round, the single best append over every drone wins; that drone's end
    state moves to the task (`extend`) and only its own bids are re-priced
    (`price`, which runs floor -> planner -> policy in the simulation). Repeats
    until no feasible append is left or every bundle holds `bundle_max` tasks.

    With bid scores that never rise as a bundle grows (diminishing marginal
    gain, ADR 0017 §2) and every drone sharing one view, this is the solution
    CBBA's consensus converges to (Choi, Brunet & How 2009), so the message
    rounds are not simulated. With `bundle_max` 1 and only free drones it
    awards exactly what `resolve` does, in the same order.

    Awards come out in award order: a drone's awards are its bundle, in order.
    """
    pool = list(tasks)
    candidates: dict[str, dict[str, Bid]] = {}
    for d in drones:
        if held[d] >= bundle_max:
            continue
        bids = (price(d, t) for t in pool)
        candidates[d] = {b.task_id: b for b in bids if b is not None and b.feasible}
    runner_up = _runners_up(_rank(b for c in candidates.values() for b in c.values()))

    size = dict(held)
    taken: set[str] = set()
    awards: list[Award] = []
    while True:
        best: Bid | None = None
        for bids in candidates.values():
            for b in bids.values():
                if best is None or _key(b) < _key(best):
                    best = b
        if best is None:
            return awards
        awards.append(_award(best, runner_up))
        taken.add(best.task_id)
        for bids in candidates.values():
            bids.pop(best.task_id, None)
        size[best.drone_id] += 1
        extend(best)
        if size[best.drone_id] >= bundle_max:
            del candidates[best.drone_id]
            continue
        rebid = (price(best.drone_id, t) for t in pool if t not in taken)
        candidates[best.drone_id] = {
            b.task_id: b for b in rebid if b is not None and b.feasible
        }
