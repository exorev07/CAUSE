"""The comms layer (ADR 0013).

What the paper leans on: off (or unbounded) it changes nothing; dropout is the
same for every policy; a drone out of contact cannot bid on news it never got,
its inspections reach ground only on reconnect, and a conflicting claim is
settled by the auction's own rule. Safety never waits on a link.
"""

from __future__ import annotations

import math
from dataclasses import replace

import pytest
from cause import comms
from cause import tasks as tasks_mod
from cause.bidding.commitment import Commitment
from cause.config import AnomalyConfig, CommsConfig, SimConfig, TrustConfig
from cause.sim import Simulation, build_commitment_policy, build_policy
from cause.types import DroneState, TaskStatus

FAR = (100.0, 10.0, 0)  # ~100 cells from either base


def comms_on(seed: int = 1, **kw: object) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(config, comms=replace(CommsConfig(enabled=True), **kw))


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


def place(sim: Simulation, drone_id: str, pos: tuple[float, float, int]) -> None:
    sim.state.drones[drone_id].pos = pos


def base_xy(sim: Simulation, offset: float = 0.0) -> tuple[float, float, int]:
    x, y, _ = sim.state.base_stations[0].cell
    return (float(x) + offset, float(y), 0)


def far_asset_task(sim: Simulation):
    """A task on the asset farthest from any base."""
    def distance(a):
        return min(math.dist(a.cell[:2], b.cell[:2]) for b in sim.state.base_stations)
    asset = max(sim.state.assets.values(), key=distance)
    return asset, tasks_mod.create_task(sim.state, asset, sim.config.tasks, origin="auto")


# -- the graph ----------------------------------------------------------------


def test_link_dropout_is_a_symmetric_hash_not_a_draw() -> None:
    assert comms.link_up(1, 5, "d-00", "d-01", 0.0)
    assert comms.link_up(1, 5, "d-00", "d-01", 0.3) == comms.link_up(1, 5, "d-01", "d-00", 0.3)
    ups = sum(comms.link_up(1, t, "d-00", "ground", 0.3) for t in range(5000))
    assert 0.65 < ups / 5000 < 0.75


def test_relay_chains_drones_to_ground_and_direct_mode_does_not() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    for i, d in enumerate(sorted(sim.state.drones)):
        place(sim, d, FAR if i > 2 else base_xy(sim, 15.0 * i))
    topo = comms.connect(sim.state, sim.config.comms, sim.config.seed)
    assert topo.ground_knows("d-02")  # 30 cells out, via d-01
    assert topo.hops["d-02"] == 2 and topo.hops["d-00"] == 1
    assert not topo.ground_knows("d-05")

    direct = replace(sim.config.comms, relay=False)
    topo = comms.connect(sim.state, direct, sim.config.seed)
    assert topo.ground_knows("d-01") and not topo.ground_knows("d-02")
    assert topo.members("d-02") == frozenset({"d-02"})


def test_a_docked_drone_is_always_in_contact() -> None:
    sim = Simulation(comms_on(range_cells=0.5, dropout=0.99))
    topo = comms.connect(sim.state, sim.config.comms, sim.config.seed)
    assert all(topo.ground_knows(d) for d in sim.state.drones)  # all start at base


# -- nothing changes unless comms bind ----------------------------------------


def _run(config: SimConfig, ticks: int = 700, commitment: str = "preempt_reserve") -> dict:
    sim = Simulation(
        config,
        policy=build_policy("urgency", config),
        commitment_policy=build_commitment_policy(commitment, config),
    )
    sim.run(ticks)
    return summary_of(sim)


def _busy_world(seed: int) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(
        config,
        assets=replace(config.assets, count=110, uncertainty_rate_max=0.0040),
        anomalies=AnomalyConfig(rate=0.01),
        trust=TrustConfig(
            defect_rate=0.002, faulty_drones=2, fault_onset_min=100, fault_onset_max=300,
            crosscheck_share=0.3, update_trust=True, maintenance_pull=True, sensing="reading",
        ),
    )


def test_unbounded_comms_reproduce_comms_off_exactly() -> None:
    off = _busy_world(4)
    on = replace(off, comms=CommsConfig(enabled=True, range_cells=math.inf))
    a, b = _run(off), _run(on)
    comms_keys = {k for k in b if k.startswith("comms_")}
    for key in comms_keys:
        a.pop(key), b.pop(key)
    assert a == b


def test_comms_off_reports_zero_comms_cost() -> None:
    summary = _run(SimConfig(seed=2), ticks=300)
    assert summary["comms_tx_per_drone_tick"] == 0.0
    assert summary["conflicting_awards"] == 0
    assert summary["late_reports"] == 0


def test_short_range_runs_and_degrades_without_grounding() -> None:
    summary = _run(replace(comms_on(seed=3, range_cells=40.0, dropout=0.2)), ticks=1500)
    assert summary["comms_out_of_contact_share"] > 0.2
    assert summary["late_reports"] > 0
    assert summary["drones_grounded"] == 0
    assert summary["tasks_completed"] > 0


# -- knowledge, reports, conflicts --------------------------------------------


def test_an_out_of_contact_drone_cannot_bid_on_news_it_never_got() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    place(sim, "d-03", FAR)
    sim.state.tick += 1
    sim._step_comms()  # d-03's view: nothing (it was never at a sync)
    _, task = far_asset_task(sim)
    sim.state.tick += 1
    sim._step_comms()
    d3 = sim.state.drones["d-03"]
    assert not sim._knows_open(d3, task)
    assert sim._knows_open(sim.state.drones["d-00"], task)


def test_the_freshest_member_tells_the_rest() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    _, task = far_asset_task(sim)
    sim._views["d-03"] = (10, {task.id})
    sim._views["d-04"] = (2, set())
    place(sim, "d-03", FAR)
    place(sim, "d-04", (FAR[0] + 5, FAR[1], 0))
    sim.state.tick = 20
    sim._step_comms()
    assert sim._knows_open(sim.state.drones["d-04"], task)


def test_an_inspection_out_of_contact_reaches_ground_on_reconnect() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    asset, task = far_asset_task(sim)
    drone = sim.state.drones["d-03"]
    drone.pos = (float(asset.cell[0]), float(asset.cell[1]), 0)
    drone.current_task_id, drone.claim_tick = task.id, 0
    drone.state, drone.inspect_ticks_left = DroneState.INSPECTING, 1
    before = asset.uncertainty = 0.6

    sim.state.tick = 100
    sim._step_comms()
    sim._step_execution()
    assert drone.state == DroneState.IDLE and len(drone.pending_reports) == 1
    assert task.status != TaskStatus.DONE and asset.uncertainty == before

    drone.pos = base_xy(sim)
    sim.state.tick = 130
    sim._step_comms()
    assert task.status == TaskStatus.DONE and task.completed_tick == 100
    assert task.assigned_drone_id == "d-03"
    assert sim.state.report_delays == [30]
    assert asset.uncertainty == min(1.0, asset.uncertainty_rate * 30)


def test_a_conflict_goes_to_the_higher_bid_and_the_loser_pays() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    _, task = far_asset_task(sim)
    a, b = sim.state.drones["d-02"], sim.state.drones["d-03"]
    for drone, value in ((a, 5.0), (b, 3.0)):
        drone.current_task_id, drone.claim_value, drone.claim_tick = task.id, value, 1
        drone.state = DroneState.MOVING
    a.claim_distance, a.distance_travelled = 0.0, 0.0
    b.claim_distance, b.distance_travelled = 10.0, 25.0
    # Ground heard only b's claim; a won it out of contact.
    task.status, task.assigned_drone_id, task.claim_value = TaskStatus.ASSIGNED, "d-03", 3.0
    place(sim, "d-02", base_xy(sim, 5.0))
    place(sim, "d-03", base_xy(sim, 6.0))

    sim.state.tick = 50
    sim._step_comms()
    assert task.assigned_drone_id == "d-02" and task.claim_value == 5.0
    assert b.current_task_id is None and b.state == DroneState.IDLE
    assert sim.state.conflicting_awards == 1
    assert sim.state.wasted_flight_distance == 15.0


def test_ground_reopens_a_task_a_drone_dropped_out_of_contact() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    _, task = far_asset_task(sim)
    task.status, task.assigned_drone_id = TaskStatus.ASSIGNED, "d-03"
    place(sim, "d-03", base_xy(sim, 3.0))  # back in contact, holding nothing
    sim.state.tick = 10
    sim._step_comms()
    assert task.status == TaskStatus.OPEN and task.assigned_drone_id is None


def test_safety_does_not_wait_on_a_link() -> None:
    sim = Simulation(comms_on(range_cells=1.0))
    drone = sim.state.drones["d-03"]
    drone.pos, drone.battery = FAR, sim.config.safety.return_to_base_battery - 1
    sim.state.tick += 1
    sim._step_comms()
    assert not sim.topology.ground_knows("d-03")
    sim._step_battery(sim.config.dt)
    assert drone.state == DroneState.RETURNING


def test_a_stranded_idle_drone_flies_back_into_contact_and_stays_biddable() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    drone = sim.state.drones["d-03"]
    drone.pos = FAR  # idle, out of contact, knowing of no task (Finding 29)
    sim.state.tick += 1
    sim._step_comms()
    sim._step_idle()
    assert drone.state == DroneState.IDLE and drone.is_available_to_bid()
    assert drone.staging in {b.cell for b in sim.state.base_stations}

    drone.pos = base_xy(sim, 5.0)  # back in contact: the idle policy decides again
    sim.state.tick += 1
    sim._step_comms()
    sim._step_idle()
    assert drone.staging is None


# -- re-auction under comms (ADR 0020) ----------------------------------------


@pytest.mark.parametrize("mode", ["reauction", "preempt_reauction"])
def test_unbounded_comms_reproduce_comms_off_under_reauction(mode: str) -> None:
    off = _busy_world(5)
    on = replace(off, comms=CommsConfig(enabled=True, range_cells=math.inf))
    a, b = _run(off, commitment=mode), _run(on, commitment=mode)
    assert a["reallocations"] > 0
    for key in {k for k in b if k.startswith("comms_")}:
        a.pop(key), b.pop(key)
    assert a == b


def _holding(sim: Simulation, drone_id: str, task, ground_knows: bool = True) -> None:
    drone = sim.state.drones[drone_id]
    drone.current_task_id, drone.claim_value, drone.claim_tick = task.id, 2.0, 1
    drone.state = DroneState.MOVING
    if ground_knows:
        task.status, task.assigned_drone_id, task.claim_value = (
            TaskStatus.ASSIGNED, drone_id, 2.0
        )


def test_a_completion_reopens_work_only_in_the_component_that_heard_it() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    sim.commitment = Commitment(reauction=True)
    assets = sorted(sim.state.assets.values(), key=lambda a: a.id)
    near = tasks_mod.create_task(sim.state, assets[0], sim.config.tasks, origin="auto")
    far = tasks_mod.create_task(sim.state, assets[1], sim.config.tasks, origin="auto")
    _holding(sim, "d-01", near)  # in contact
    _holding(sim, "d-04", far)  # out of contact, ground heard the claim earlier
    place(sim, "d-01", base_xy(sim, 5.0))
    place(sim, "d-03", FAR)
    place(sim, "d-04", (FAR[0] + 5, FAR[1], 0))
    sim._freed_since_auction = {"d-03"}  # finished out there last tick

    sim.state.tick = 10
    sim._step_comms()
    released = sim._step_reauction()
    assert set(released) == {"d-04"}
    assert sim.state.drones["d-01"].current_task_id == near.id
    idx = sim.topology.index["d-04"]
    assert far.id in sim._comp_open[idx]
    # Ground hears nothing until a sync.
    assert far.status == TaskStatus.ASSIGNED and far.assigned_drone_id == "d-04"


def test_a_handover_out_of_contact_is_not_a_conflict() -> None:
    sim = Simulation(comms_on(range_cells=20.0))
    _, task = far_asset_task(sim)
    _holding(sim, "d-04", task)  # ground's view: d-04 holds it at a high bid
    task.claim_value = 9.0
    _holding(sim, "d-03", task, ground_knows=False)  # won it from d-04 out there
    sim._supersedes["d-03"] = (task.id, frozenset({"d-04"}))
    sim.state.drones["d-04"].current_task_id = None
    sim.state.drones["d-04"].state = DroneState.IDLE
    place(sim, "d-03", base_xy(sim, 5.0))  # back in contact
    place(sim, "d-04", FAR)  # still out

    sim.state.tick = 30
    sim._step_comms()
    assert task.assigned_drone_id == "d-03"
    assert sim.state.drones["d-03"].current_task_id == task.id
    assert sim.state.conflicting_awards == 0
    assert "d-03" not in sim._supersedes  # spent once ground heard it


def test_reauction_under_short_range_comms_works_without_grounding() -> None:
    config = replace(_busy_world(6), trust=TrustConfig(),
                     comms=CommsConfig(enabled=True, range_cells=40.0))
    firm = _run(config, ticks=1500, commitment="preempt")
    both = _run(config, ticks=1500, commitment="preempt_reauction")
    assert both["drones_grounded"] == 0
    assert both["reallocations"] > firm["reallocations"]
    assert both["tasks_completed"] >= 0.9 * firm["tasks_completed"]
