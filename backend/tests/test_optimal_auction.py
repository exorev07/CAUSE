"""The optimal (Hungarian) resolver: the reference greedy is compared against.

It only means something if it is a fair comparison: same bids in, the same
one-task-per-drone rule, and never fewer awards than greedy would make.
"""

from __future__ import annotations

from itertools import permutations

import pytest
from cause.bidding import auction
from cause.bidding.idle import HoldIdlePolicy
from cause.config import AuctionConfig, SimConfig
from cause.metrics import MetricsLogger
from cause.sim import (
    Simulation,
    auction_of,
    build_policy,
    policy_label,
    split_policy_spec,
)
from cause.types import Bid

pytest.importorskip("scipy")


def bid(drone_id: str, task_id: str, value: float) -> Bid:
    return Bid(drone_id=drone_id, task_id=task_id, value=value,
               components={"info_value": value}, path_cost=1.0)


def total(awards: list) -> float:
    return sum(a.value for a in awards)


# Greedy gives d-00 its best task and strands d-01 on a poor one; the optimal
# matching swaps them. The textbook case where greedy is not optimal.
CROSSED = [
    bid("d-00", "t-1", 1.0),
    bid("d-00", "t-2", 0.9),
    bid("d-01", "t-1", 0.8),
    bid("d-01", "t-2", 0.1),
]


def test_optimal_beats_greedy_where_greedy_is_myopic() -> None:
    greedy = auction.resolve(CROSSED)
    optimal = auction.resolve_optimal(CROSSED)
    assert total(greedy) == pytest.approx(1.1)
    assert total(optimal) == pytest.approx(1.7)
    assert {(a.drone_id, a.task_id) for a in optimal} == {("d-00", "t-2"), ("d-01", "t-1")}


def test_optimal_matches_brute_force_when_everyone_bids_on_everything() -> None:
    """With complete bids every maximal matching has the same size, so the
    shift is a constant and the result must be the true max-value matching."""
    drones, tasks = range(3), range(5)
    value = {(d, t): ((d * 7 + t * 3) % 11) / 10 - 0.4 for d in drones for t in tasks}
    bids = [bid(f"d-0{d}", f"t-{t}", v) for (d, t), v in value.items()]
    best = max(sum(value[d, t] for d, t in zip(drones, perm, strict=True))
               for perm in permutations(tasks, len(drones)))
    assert total(auction.resolve_optimal(bids)) == pytest.approx(best)
    assert total(auction.resolve_optimal(bids)) >= total(auction.resolve(bids)) - 1e-9


def test_negative_bids_are_still_awarded() -> None:
    """Every bid formula here is mostly -path_cost, so most bids are negative.
    The shift must keep them worth more than leaving a drone idle."""
    awards = auction.resolve_optimal([bid("d-00", "t-1", -3.0), bid("d-01", "t-2", -0.5)])
    assert len(awards) == 2


def test_one_task_per_drone_and_one_drone_per_task() -> None:
    bids = [bid(f"d-0{d}", f"t-{t}", -abs(d - t) - 0.1 * t) for d in range(4) for t in range(6)]
    awards = auction.resolve_optimal(bids)
    assert len({a.drone_id for a in awards}) == len(awards)
    assert len({a.task_id for a in awards}) == len(awards)
    assert len(awards) == 4  # maximal: four drones, six tasks, all bid on everything


def test_infeasible_bids_are_ignored() -> None:
    infeasible = Bid(drone_id="d-09", task_id="t-1", value=99.0, components={},
                     path_cost=0.0, feasible=False)
    awards = auction.resolve_optimal([infeasible, bid("d-00", "t-1", 0.1)])
    assert [a.drone_id for a in awards] == ["d-00"]  # the huge infeasible bid is ignored
    non_finite = bid("d-01", "t-1", float("-inf"))
    assert auction.resolve_optimal([non_finite]) == []
    assert auction.resolve_optimal([]) == []


def test_runner_up_is_never_the_winner() -> None:
    for award in auction.resolve_optimal(CROSSED):
        assert award.runner_up_drone_id != award.drone_id


def test_optimal_is_deterministic() -> None:
    first = auction.resolve_optimal(CROSSED)
    for _ in range(5):
        again = auction.resolve_optimal(list(reversed(CROSSED)))
        assert [(a.drone_id, a.task_id) for a in again] == [
            (a.drone_id, a.task_id) for a in first]


# -- wiring ------------------------------------------------------------------


def test_spec_names_the_resolver_without_changing_the_policy() -> None:
    assert split_policy_spec("urgency+preempt+optimal") == ("urgency", "hold", "preempt")
    assert auction_of("urgency+preempt+optimal") == "optimal"
    assert auction_of("urgency+preempt") == "greedy"
    label = policy_label(build_policy("urgency", SimConfig()), HoldIdlePolicy(),
                         resolver="optimal")
    assert label == "urgency+optimal"
    assert auction_of(label) == "optimal"


def test_unknown_resolver_is_rejected() -> None:
    with pytest.raises(ValueError, match="resolver"):
        Simulation(SimConfig(auction=AuctionConfig(resolver="hungarian")))


def test_a_fleet_runs_on_the_optimal_resolver() -> None:
    def summary() -> dict:
        config = SimConfig(seed=3, auction=AuctionConfig(resolver="optimal"))
        sim = Simulation(config, metrics=MetricsLogger())
        sim.run(300)
        out = sim.metrics.summarise(sim.state, config, "fixed+optimal")
        out.pop("run_id")
        return out

    first = summary()
    assert first["tasks_completed"] > 0
    assert summary() == first
