"""Single-round sealed-bid auction with greedy conflict resolution.

Named `GreedyAuction`, not CBBA, on purpose: real CBBA needs bundle construction
and a consensus phase, which arrive in Step 6 as `CBBAAuction` behind this same
interface. Nothing here should imply CBBA already exists. See ADR 0001.

This is also baseline #2's auction mechanism, so it ships permanently.

The ordering inside `collect_bids` is the architecturally important part:

    SafetyFloor.allows()  ->  planner.plan()  ->  policy.score()

Floor first, so a policy is never consulted about a forbidden bid. Planner second,
so route cost is real before it is scored -- and because A* is the expensive part,
skipping it for floor-rejected candidates is also the fast path.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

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
