"""CBBA task bundles (ADR 0017).

What has to hold for the comparison with greedy to mean anything: at one task
per bundle it *is* greedy, bit for bit; a bundle bid is priced on arrival time
through the same policy; the floor covers the whole bundle; and no task is ever
held by two drones or by none.
"""

from __future__ import annotations

import itertools
from dataclasses import replace

import pytest
from cause.bidding import auction
from cause.bidding.fixed import NearestTaskBidPolicy
from cause.bidding.policy import BidContext, Observation, TaskView
from cause.config import AuctionConfig, CommsConfig, SimConfig
from cause.metrics import MetricsLogger
from cause.sim import Simulation, auction_of, build_observation, split_policy_spec
from cause.types import Bid, DroneState, TaskStatus


def bid(drone_id: str, task_id: str, value: float) -> Bid:
    return Bid(drone_id=drone_id, task_id=task_id, value=value,
               components={"path_cost": value}, path_cost=1.0)


def bundled(resolver: str = "cbba", bundle_max: int = 3, seed: int = 3) -> SimConfig:
    return SimConfig(seed=seed, auction=AuctionConfig(resolver=resolver, bundle_max=bundle_max))


def summary(sim: Simulation) -> dict:
    s = sim.metrics.summarise(sim.state, sim.config, "x")
    s.pop("run_id")  # wall-clock default (CLAUDE.md gotcha)
    return s


def claims_consistent(sim: Simulation) -> None:
    held: dict[str, str] = {}
    for d in sim.state.drones.values():
        if d.bundle:
            assert d.bundle[0] == d.current_task_id
        for task_id in d.bundle:
            assert task_id not in held, f"{task_id} held twice"
            held[task_id] = d.id
            task = sim.state.tasks[task_id]
            assert task.assigned_drone_id == d.id
            assert task.status in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)
    for task in sim.state.tasks.values():
        if task.status == TaskStatus.ASSIGNED:
            assert task.id in held, f"{task.id} assigned but in no bundle"


# -- the resolver ------------------------------------------------------------


def test_one_task_bundles_are_greedy_on_any_bids() -> None:
    values = [0.3, 0.9, 0.1, 0.5, 0.9, 0.2, 0.7, 0.4, 0.6]
    bids = [bid(f"d-0{i}", f"t-{j}", v)
            for (i, j), v in zip(itertools.product(range(3), range(3)), values, strict=True)]
    table = {(b.drone_id, b.task_id): b for b in bids}
    awards = auction.resolve_bundles(
        ["d-00", "d-01", "d-02"], dict.fromkeys(["d-00", "d-01", "d-02"], 0),
        ["t-0", "t-1", "t-2"], lambda d, t: table[(d, t)], lambda b: None, 1,
    )
    assert awards == auction.resolve(bids)


def test_a_drone_takes_a_second_task_when_it_bids_best() -> None:
    # d-00 is best for both; at bundle_max 2 it takes both, the far d-01 none.
    table = {("d-00", "t-1"): 0.9, ("d-00", "t-2"): 0.8, ("d-01", "t-1"): 0.1,
             ("d-01", "t-2"): 0.2}
    awards = auction.resolve_bundles(
        ["d-00", "d-01"], {"d-00": 0, "d-01": 0}, ["t-1", "t-2"],
        lambda d, t: bid(d, t, table[(d, t)]), lambda b: None, 2,
    )
    assert [(a.drone_id, a.task_id) for a in awards] == [("d-00", "t-1"), ("d-00", "t-2")]


def test_a_drone_is_repriced_after_each_award() -> None:
    # After its first award d-00's bids fall (it is further away in time), so
    # d-01 wins the second task.
    level = {"d-00": 0.0}

    def price(d: str, t: str) -> Bid:
        base = {"d-00": 0.9, "d-01": 0.5}[d]
        return bid(d, t, base - level.get(d, 0.0))

    def extend(b: Bid) -> None:
        level[b.drone_id] = level.get(b.drone_id, 0.0) + 0.6

    awards = auction.resolve_bundles(
        ["d-00", "d-01"], {"d-00": 0, "d-01": 0}, ["t-1", "t-2"], price, extend, 3,
    )
    assert [(a.drone_id, a.task_id) for a in awards] == [("d-00", "t-1"), ("d-01", "t-2")]


def test_a_full_bundle_does_not_bid() -> None:
    awards = auction.resolve_bundles(
        ["d-00"], {"d-00": 3}, ["t-1"], lambda d, t: bid(d, t, 1.0), lambda b: None, 3,
    )
    assert awards == []


# -- the policy seam ---------------------------------------------------------


def test_queued_work_counts_as_distance() -> None:
    obs = Observation(tick=0, self_id="d-00", self_pos=(0.0, 0.0, 0), self_battery=100.0,
                      self_trust=1.0, self_state=DroneState.MOVING, self_bundle_size=1,
                      home_base=(0, 0, 0))
    view = TaskView(task_id="t", cell=(5, 5, 0), info_value=0.4, priority=0,
                    requires_close_inspection=False, created_tick=0)
    policy = NearestTaskBidPolicy()
    near_but_busy = BidContext(obs, view, path_cost=3.0, path_length=3, lead_cells=60.0)
    far_but_free = BidContext(obs, view, path_cost=20.0, path_length=20)
    assert policy.score(far_but_free)[0] > policy.score(near_but_busy)[0]
    assert policy.score(replace(far_but_free, lead_cells=0.0)) == policy.score(far_but_free)


def test_the_floor_covers_the_whole_bundle() -> None:
    sim = Simulation(bundled())
    # Any task will do: `_price` reads where it is, not whether it is open (tasks
    # are usually awarded in the tick they appear, so few are open at a boundary).
    for _ in range(400):
        sim.tick()
        if sim.state.tasks:
            break
    assert sim.state.tasks
    drone = next(iter(sim.state.drones.values()))
    task = next(iter(sim.state.tasks.values()))
    obs = build_observation(sim.state, drone, sim.grid.revision)
    assert sim._price(drone, task, obs, obs, drone.cell, False) is not None
    # The same leg behind work that already spends the battery is refused.
    assert sim._price(drone, task, obs, obs, drone.cell, False, 50.0, drone.battery) is None


# -- in the simulation ---------------------------------------------------------


def test_one_task_bundles_reproduce_greedy() -> None:
    greedy = Simulation(SimConfig(seed=3))
    one = Simulation(bundled(bundle_max=1))
    greedy.run(700)
    one.run(700)
    assert summary(one) == summary(greedy)


@pytest.mark.parametrize("resolver", ["cbba", "cbba_firm"])
def test_bundles_form_and_claims_stay_consistent(resolver: str) -> None:
    sim = Simulation(bundled(resolver))
    longest = 0
    for _ in range(12):
        sim.run(60)
        claims_consistent(sim)
        longest = max(longest, *(len(d.bundle) for d in sim.state.drones.values()))
    assert longest >= 2
    assert sim.state.bundle_appends > 0
    assert sim.state.bundle_promotions > 0
    assert all(d.state != DroneState.GROUNDED for d in sim.state.drones.values())


def test_a_firm_tail_is_held_until_reached() -> None:
    sim = Simulation(bundled("cbba_firm"))
    tails: dict[str, str] = {}
    for _ in range(600):
        sim.tick()
        for d in sim.state.drones.values():
            for task_id in d.bundle[1:]:
                assert tails.setdefault(task_id, d.id) == d.id
    assert tails


def test_a_replanned_tail_goes_back_in_the_pool_each_round() -> None:
    sim = Simulation(bundled("cbba"))
    sim.run(400)
    appends = sim.state.bundle_appends
    sim.run(200)
    # Every held tail is re-awarded each tick, so appends far outrun promotions.
    assert sim.state.bundle_appends - appends > sim.state.bundle_promotions


def test_abandoning_a_task_releases_the_whole_bundle() -> None:
    sim = Simulation(bundled("cbba_firm"))
    for _ in range(800):
        sim.tick()
        holder = next((d for d in sim.state.drones.values() if len(d.bundle) > 1), None)
        if holder is not None:
            break
    assert holder is not None
    tail = holder.bundle[1:]
    sim._abandon(holder, "test")
    assert holder.bundle == []
    for task_id in tail:
        assert sim.state.tasks[task_id].status == TaskStatus.OPEN
        assert sim.state.tasks[task_id].assigned_drone_id is None


# -- configuration -----------------------------------------------------------


def test_spec_parts_name_the_bundle_resolvers() -> None:
    assert split_policy_spec("urgency+preempt+cbba_firm") == ("urgency", "hold", "preempt")
    assert auction_of("urgency+preempt+cbba_firm") == "cbba_firm"
    assert auction_of("nearest+cbba") == "cbba"


def test_bundles_refuse_comms() -> None:
    with pytest.raises(ValueError, match="comms"):
        Simulation(replace(bundled(), comms=CommsConfig(enabled=True)))


def test_bundle_max_must_be_positive() -> None:
    with pytest.raises(ValueError, match="bundle_max"):
        Simulation(bundled(bundle_max=0), metrics=MetricsLogger())
