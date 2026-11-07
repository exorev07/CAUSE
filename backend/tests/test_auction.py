"""Auction correctness and the structural safety guarantee.

The most important test here is `test_policy_is_never_consulted_below_floor`: the
paper claims the learned policy cannot override a hard safety constraint, and that
claim is only defensible if the floor is evaluated *before* the policy is called.
These tests check the architecture, not just the output.
"""

from __future__ import annotations

import random

import pytest
from cause.bidding import auction
from cause.bidding.fixed import FixedFormulaBidPolicy
from cause.bidding.policy import BidContext, BidPolicy, Observation, TaskView
from cause.bidding.safety import SafetyFloor
from cause.config import BidWeights, SafetyConfig, SimConfig
from cause.sim import Simulation
from cause.types import Bid, DroneState, TaskStatus


def make_obs(battery: float = 100.0, trust: float = 1.0, wind: float = 0.0) -> Observation:
    return Observation(
        tick=10,
        self_id="d-00",
        self_pos=(0.0, 0.0, 0),
        self_battery=battery,
        self_trust=trust,
        self_state=DroneState.IDLE,
        self_bundle_size=0,
        home_base=(0, 0, 0),
        wind_speed=wind,
    )


def make_view(info_value: float = 0.5, priority: int = 0) -> TaskView:
    return TaskView(
        task_id="task-00001",
        cell=(5, 5, 0),
        info_value=info_value,
        priority=priority,
        requires_close_inspection=False,
        created_tick=0,
    )


def bid(drone_id: str, task_id: str, value: float) -> Bid:
    return Bid(
        drone_id=drone_id,
        task_id=task_id,
        value=value,
        components={"info_value": value},
        path_cost=1.0,
    )


# -- winner determination -------------------------------------------------


def test_highest_bid_wins() -> None:
    awards = auction.resolve([bid("d-00", "t-1", 0.2), bid("d-01", "t-1", 0.9)])
    assert len(awards) == 1
    assert awards[0].drone_id == "d-01"


def test_one_task_per_drone() -> None:
    """A drone that wins its best task must not also win a second one."""
    awards = auction.resolve(
        [bid("d-00", "t-1", 0.9), bid("d-00", "t-2", 0.8), bid("d-01", "t-2", 0.1)]
    )
    assert len(awards) == 2
    assert {a.drone_id for a in awards} == {"d-00", "d-01"}
    by_drone = {a.drone_id: a.task_id for a in awards}
    assert by_drone["d-00"] == "t-1"  # its stronger bid
    assert by_drone["d-01"] == "t-2"  # picks up the leftover


def test_no_task_assigned_twice() -> None:
    awards = auction.resolve(
        [bid("d-00", "t-1", 0.9), bid("d-01", "t-1", 0.8), bid("d-02", "t-1", 0.7)]
    )
    assert len(awards) == 1
    assert len({a.task_id for a in awards}) == 1


def test_runner_up_is_recorded() -> None:
    """Powers the dashboard's 'who else wanted this' explainability panel."""
    awards = auction.resolve(
        [bid("d-00", "t-1", 0.9), bid("d-01", "t-1", 0.55), bid("d-02", "t-1", 0.2)]
    )
    assert awards[0].runner_up_drone_id == "d-01"
    assert awards[0].runner_up_value == 0.55


def test_infeasible_bids_are_dropped() -> None:
    infeasible = Bid(
        drone_id="d-09",
        task_id="t-1",
        value=99.0,
        components={},
        path_cost=0.0,
        feasible=False,
        reject_reason="unreachable",
    )
    awards = auction.resolve([infeasible, bid("d-00", "t-1", 0.1)])
    assert len(awards) == 1
    assert awards[0].drone_id == "d-00"  # the huge infeasible bid is ignored


def test_empty_bid_set_yields_no_awards() -> None:
    assert auction.resolve([]) == []


def test_ties_break_deterministically() -> None:
    """Equal bids must resolve the same way every run, or seeds stop reproducing."""
    bids = [bid("d-02", "t-1", 0.5), bid("d-01", "t-1", 0.5), bid("d-00", "t-1", 0.5)]
    first = auction.resolve(bids)
    for _ in range(5):
        assert [a.drone_id for a in auction.resolve(bids)] == [a.drone_id for a in first]
    assert first[0].drone_id == "d-00"  # lowest id wins a tie


# -- the safety floor -----------------------------------------------------


def test_floor_refuses_below_battery_threshold() -> None:
    floor = SafetyFloor(SafetyConfig(min_battery_to_bid=20.0))
    assert floor.allows(make_obs(battery=20.5), make_view())
    verdict = floor.check(make_obs(battery=19.9), make_view())
    assert not verdict.allowed
    assert "battery" in verdict.reason


def test_floor_refuses_in_severe_wind() -> None:
    floor = SafetyFloor(SafetyConfig(max_wind_speed=12.0))
    assert floor.allows(make_obs(wind=11.0), make_view())
    verdict = floor.check(make_obs(wind=13.0), make_view())
    assert not verdict.allowed
    assert "wind" in verdict.reason


def test_floor_ignores_task_value_entirely() -> None:
    """The floor is a predicate, not a weight: no task is valuable enough."""
    floor = SafetyFloor(SafetyConfig(min_battery_to_bid=20.0))
    assert not floor.allows(make_obs(battery=5.0), make_view(info_value=1.0, priority=5))


def test_sortie_floor_refuses_a_trip_that_would_end_below_return_threshold() -> None:
    floor = SafetyFloor(SafetyConfig(return_to_base_battery=25.0))
    assert floor.check_sortie(battery=40.0, sortie_energy=10.0).allowed
    verdict = floor.check_sortie(battery=30.0, sortie_energy=10.0)
    assert not verdict.allowed
    assert "sortie" in verdict.reason


def test_sortie_floor_closes_the_dock_recall_loop() -> None:
    """A drone docked just under the return threshold must not be able to bid.

    The battery floor (20%) sits below the return threshold (25%), so without the
    sortie check a drone at 24% wins a task, is recalled the next tick, re-docks,
    and repeats -- thousands of recalls a run once energy actually binds.
    """
    floor = SafetyFloor(SafetyConfig(min_battery_to_bid=20.0, return_to_base_battery=25.0))
    assert floor.allows(make_obs(battery=24.0), make_view())
    shortest = floor.sortie_energy(path_cost=1.0, inspect_ticks=1)
    assert not floor.check_sortie(24.0, shortest).allowed


def test_must_return_to_base_conditions() -> None:
    floor = SafetyFloor(SafetyConfig(return_to_base_battery=25.0, max_wind_speed=12.0))
    assert floor.must_return_to_base(80.0, 4.0) is None
    assert floor.must_return_to_base(20.0, 4.0) == "low_battery"
    assert floor.must_return_to_base(80.0, 15.0) == "severe_weather"


class _RecordingPolicy:
    """Stands in for a learned policy and records every call it receives."""

    name = "recording"

    def __init__(self) -> None:
        self.calls: list[BidContext] = []

    def score(self, ctx: BidContext) -> tuple[float, dict[str, float]]:
        self.calls.append(ctx)
        # A learned policy could emit an arbitrarily large bid. The floor must
        # make that irrelevant by never letting it be asked in the first place.
        return 1e9, {"rogue": 1e9}


def test_policy_is_never_consulted_below_floor() -> None:
    """THE STRUCTURAL GUARANTEE.

    Drains every drone below the bidding floor, then runs ticks with a policy
    that would bid enormously if asked. If the ordering in `_step_auction` is
    ever changed to floor-after-policy, this test fails -- which is the point.
    """
    policy = _RecordingPolicy()
    sim = Simulation(SimConfig(seed=3), policy=policy)

    # Below the floor, but above zero so nothing is GROUNDED (which would make
    # drones ineligible for an unrelated reason and weaken the test).
    for drone in sim.state.drones.values():
        drone.battery = 5.0

    for asset in sim.state.assets.values():
        asset.uncertainty = 1.0  # guarantee there are tasks worth bidding on

    for _ in range(30):
        sim.tick()
        for drone in sim.state.drones.values():
            drone.battery = 5.0  # hold them below the floor

    assert sum(1 for t in sim.state.tasks.values() if t.status == TaskStatus.OPEN) > 0
    assert policy.calls == [], "policy was consulted for a bid the floor forbids"
    assert all(d.current_task_id is None for d in sim.state.drones.values())


def test_policy_is_consulted_when_floor_allows() -> None:
    """The mirror of the above: proves the previous test is not vacuous."""
    policy = _RecordingPolicy()
    sim = Simulation(SimConfig(seed=3), policy=policy)
    for asset in sim.state.assets.values():
        asset.uncertainty = 1.0

    for _ in range(5):
        sim.tick()

    assert policy.calls, "healthy drones should have been scored"


# -- the fixed formula ----------------------------------------------------


def test_fixed_policy_prefers_higher_info_value() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    obs = make_obs()
    low = BidContext(obs, make_view(info_value=0.2), path_cost=10.0, path_length=10)
    high = BidContext(obs, make_view(info_value=0.9), path_cost=10.0, path_length=10)
    assert policy.score(high)[0] > policy.score(low)[0]


def test_fixed_policy_prefers_closer_tasks() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    obs = make_obs()
    near = BidContext(obs, make_view(), path_cost=5.0, path_length=5)
    far = BidContext(obs, make_view(), path_cost=100.0, path_length=100)
    assert policy.score(near)[0] > policy.score(far)[0]


def test_fixed_policy_penalises_low_battery() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    ctx_full = BidContext(make_obs(battery=100.0), make_view(), path_cost=10.0, path_length=10)
    ctx_low = BidContext(make_obs(battery=30.0), make_view(), path_cost=10.0, path_length=10)
    assert policy.score(ctx_full)[0] > policy.score(ctx_low)[0]


def test_fixed_battery_term_is_large_enough_to_swing_an_auction() -> None:
    """Guards the inert-term regression: squared depletion gave ~-0.003 here.

    Two drones, same task and route, one at 95% and one at 45%: the battery
    difference must be comparable to a real route difference, not noise.
    """
    policy = FixedFormulaBidPolicy(BidWeights())
    full = BidContext(make_obs(battery=95.0), make_view(), path_cost=40.0, path_length=40)
    low = BidContext(make_obs(battery=45.0), make_view(), path_cost=40.0, path_length=40)
    gap = policy.score(full)[1]["battery"] - policy.score(low)[1]["battery"]
    assert gap > 0.1


def test_fixed_battery_term_prices_the_sortie_not_just_current_charge() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    obs = make_obs(battery=80.0)
    cheap = BidContext(obs, make_view(), path_cost=10.0, path_length=10, sortie_energy=2.0)
    costly = BidContext(obs, make_view(), path_cost=10.0, path_length=10, sortie_energy=30.0)
    assert policy.score(cheap)[1]["battery"] > policy.score(costly)[1]["battery"]


def test_fixed_policy_respects_manager_priority() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    obs = make_obs()
    plain = BidContext(obs, make_view(priority=0), path_cost=10.0, path_length=10)
    urgent = BidContext(obs, make_view(priority=5), path_cost=10.0, path_length=10)
    assert policy.score(urgent)[0] > policy.score(plain)[0]


def test_unreachable_context_scores_negative_infinity() -> None:
    policy = FixedFormulaBidPolicy(BidWeights())
    ctx = BidContext(make_obs(), make_view(), path_cost=0.0, path_length=0, reachable=False)
    value, _ = policy.score(ctx)
    assert value == float("-inf")


def test_components_are_always_populated() -> None:
    """Invariant: the explainability panel and the paper depend on these."""
    policy = FixedFormulaBidPolicy(BidWeights())
    _, components = policy.score(
        BidContext(make_obs(), make_view(), path_cost=10.0, path_length=10)
    )
    assert set(components) == {"info_value", "priority", "path_cost", "battery", "trust"}
    assert all(isinstance(v, float) for v in components.values())


def test_fixed_policy_satisfies_the_protocol() -> None:
    assert isinstance(FixedFormulaBidPolicy(BidWeights()), BidPolicy)


# --------------------------------------------------------------------------- #
# Lazy pricing (roadmap item 15): an exact speed-up, so equality is the test
# --------------------------------------------------------------------------- #


def _lazy_case(rng: random.Random) -> tuple[list[auction.Candidate], dict[tuple[str, str], Bid]]:
    """Random drones x tasks, values on a coarse grid so ties are common."""
    drones = [f"d-{i:02d}" for i in range(rng.randint(1, 7))]
    tasks = [f"task-{j:05d}" for j in range(rng.randint(1, 12))]
    candidates: list[auction.Candidate] = []
    bids: dict[tuple[str, str], Bid] = {}
    for d in drones:
        for t in tasks:
            if rng.random() < 0.15:
                continue  # refused by the floor: never a candidate
            value = rng.randint(-8, 0) / 4.0
            bound = value + rng.choice([0.0, 0.0, 0.25, rng.random() * 3])
            candidates.append(auction.Candidate(bound, t, d, (d, t)))
            if rng.random() < 0.85:  # otherwise A* finds no route
                bids[(d, t)] = Bid(
                    drone_id=d, task_id=t, value=value, components={"v": value}, path_cost=0.0
                )
    return candidates, bids


def test_lazy_resolve_matches_greedy_exactly() -> None:
    """Same awards, in the same order, with the same runner-ups, on 2000 random rounds."""
    rng = random.Random(7)
    for _ in range(2000):
        candidates, bids = _lazy_case(rng)
        lazy, priced = auction.resolve_lazy(candidates, lambda c, bids=bids: bids.get(c.handle))
        assert lazy == auction.resolve(bids.values())
        assert all(bids[(b.drone_id, b.task_id)] is b for b in priced)


def test_lazy_resolve_skips_bids_that_cannot_matter() -> None:
    """One drone, two tasks: the far task's bound loses outright, so it is never priced."""
    near = Bid(drone_id="d-00", task_id="task-00001", value=-0.1, components={}, path_cost=0.0)
    asked: list[str] = []

    def evaluate(c: auction.Candidate) -> Bid | None:
        asked.append(c.task_id)
        return near if c.task_id == "task-00001" else None

    candidates = [
        auction.Candidate(-0.05, "task-00001", "d-00"),
        auction.Candidate(-0.9, "task-00002", "d-00"),
    ]
    awards, _ = auction.resolve_lazy(candidates, evaluate)
    assert [a.task_id for a in awards] == ["task-00001"]
    assert asked == ["task-00001"]


def test_lazy_resolve_refuses_a_bound_below_its_bid() -> None:
    bid = Bid(drone_id="d-00", task_id="task-00001", value=0.5, components={}, path_cost=0.0)
    with pytest.raises(ValueError, match="above its bound"):
        auction.resolve_lazy([auction.Candidate(0.4, "task-00001", "d-00")], lambda c: bid)

