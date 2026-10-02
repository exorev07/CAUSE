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

from collections.abc import Iterable

from ..types import Award, Bid


def resolve(bids: Iterable[Bid]) -> list[Award]:
    """Greedy winner determination: highest bid wins, one task per drone.

    Not globally optimal -- a Hungarian assignment would do better. That is the
    intended behaviour: this models a decentralized market where agents commit
    greedily, which is the system under study, not a solver to be perfected.

    Ties break on (task_id, drone_id) so a run reproduces exactly from its seed.
    """
    ranked = sorted(
        (b for b in bids if b.feasible),
        key=lambda b: (-b.value, b.task_id, b.drone_id),
    )

    # Runners-up come from the same ranking, so they are the genuine
    # second-highest bidder -- the explainability panel's "who else wanted this".
    runner_up: dict[str, Bid] = {}
    best: dict[str, Bid] = {}
    for bid in ranked:
        if bid.task_id not in best:
            best[bid.task_id] = bid
        elif bid.task_id not in runner_up:
            runner_up[bid.task_id] = bid

    awards: list[Award] = []
    claimed_drones: set[str] = set()
    claimed_tasks: set[str] = set()

    for bid in ranked:
        if bid.drone_id in claimed_drones or bid.task_id in claimed_tasks:
            continue
        claimed_drones.add(bid.drone_id)
        claimed_tasks.add(bid.task_id)

        second = runner_up.get(bid.task_id)
        awards.append(
            Award(
                task_id=bid.task_id,
                drone_id=bid.drone_id,
                value=bid.value,
                components=bid.components,
                runner_up_drone_id=second.drone_id if second else None,
                runner_up_value=second.value if second else None,
            )
        )

    return awards
