"""Whole-simulation behaviour: determinism, invariants, and fleet health.

Determinism is not a nicety here -- the experiment campaign compares runs that
must differ *only* in the variable under test. If a seeded run stops reproducing,
every number in the paper becomes unverifiable.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from cause.config import AssetConfig, SimConfig
from cause.metrics import gini
from cause.sim import Simulation, build_observation, task_view
from cause.tasks import inject_region_priority
from cause.types import DroneState, NoFlyZone, TaskStatus


def run(ticks: int = 1200, seed: int = 42, **kwargs) -> Simulation:
    sim = Simulation(SimConfig(seed=seed, **kwargs))
    sim.run(ticks)
    return sim


# -- determinism ----------------------------------------------------------


def test_identical_seeds_produce_identical_runs() -> None:
    a, b = run(800, seed=11), run(800, seed=11)

    def fingerprint(sim: Simulation) -> list:
        return [
            (d.id, round(d.pos[0], 9), round(d.pos[1], 9), round(d.battery, 9), d.state.value)
            for d in sim.state.drones.values()
        ]

    assert fingerprint(a) == fingerprint(b)
    assert len(a.state.tasks) == len(b.state.tasks)
    assert a.metrics.latest == b.metrics.latest


def test_different_seeds_diverge() -> None:
    a, b = run(800, seed=1), run(800, seed=2)
    assert [round(d.pos[0], 6) for d in a.state.drones.values()] != [
        round(d.pos[0], 6) for d in b.state.drones.values()
    ]


# -- core invariants ------------------------------------------------------


def test_no_drone_holds_two_tasks() -> None:
    sim = run(1500)
    for drone in sim.state.drones.values():
        assert len(drone.bundle) <= 1  # greedy never bundles; see test_bundles.py


def test_no_task_is_assigned_to_two_drones() -> None:
    sim = run(1500)
    holders: dict[str, str] = {}
    for drone in sim.state.drones.values():
        if drone.current_task_id is None:
            continue
        assert drone.current_task_id not in holders
        holders[drone.current_task_id] = drone.id


def test_assigned_tasks_agree_with_drone_state() -> None:
    """Task.assigned_drone_id and Drone.current_task_id must not drift apart."""
    sim = run(1500)
    for task in sim.state.tasks.values():
        if task.status not in (TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS):
            continue
        assert task.assigned_drone_id is not None
        drone = sim.state.drones[task.assigned_drone_id]
        assert drone.current_task_id == task.id


def test_battery_stays_in_range() -> None:
    sim = run(2000)
    for drone in sim.state.drones.values():
        assert 0.0 <= drone.battery <= 100.0


def test_no_drone_bids_below_the_safety_floor() -> None:
    """The floor's observable consequence, checked over a long run."""
    sim = Simulation(SimConfig(seed=5))
    threshold = sim.config.safety.min_battery_to_bid
    for _ in range(2500):
        sim.tick()
        for drone in sim.state.drones.values():
            if drone.state == DroneState.MOVING and drone.current_task_id is not None:
                # It may have *become* low while flying; it must not have been
                # below the floor at the moment it was awarded the task.
                task = sim.state.tasks[drone.current_task_id]
                if task.assigned_tick == sim.state.tick:
                    assert drone.battery >= threshold


def test_drones_never_occupy_blocked_cells() -> None:
    sim = run(2000)
    for drone in sim.state.drones.values():
        assert sim.grid.is_free(drone.cell), f"{drone.id} inside an obstacle"


def test_fleet_reaches_equilibrium_without_grounding() -> None:
    """Tuned parameters must let the fleet keep up with belief decay.

    Guards the Step-2 tuning: before it, drain was high enough that the fleet
    spent its life commuting, uncertainty saturated at 1.0 and throughput
    collapsed. Loose bounds -- this catches a regression, not a small drift.
    """
    sim = run(6000)
    summary = sim.metrics.summarise(sim.state, sim.config, "fixed")

    assert summary["drones_grounded"] == 0
    assert summary["completion_rate"] > 0.90
    assert summary["final_mean_uncertainty"] < 0.80  # not saturating
    assert summary["load_gini"] < 0.35  # work is reasonably shared


def test_energy_bound_fleet_recharges_without_recall_churn() -> None:
    """When energy binds, drones must cycle through the dock, not thrash at it.

    Before the sortie floor, a drone docked at ~24% re-won work every tick and
    was recalled every tick: thousands of recalls per run. Loose bound -- a
    healthy run at this drain sees a few dozen.
    """
    config = SimConfig(seed=3)
    config = replace(config, drones=replace(config.drones, drain_move=0.08, charge_rate=0.3))
    sim = Simulation(config)
    recalls = 0
    previous = {d.id: d.state for d in sim.state.drones.values()}
    for _ in range(4000):
        sim.tick()
        for drone in sim.state.drones.values():
            if drone.state == DroneState.RETURNING and previous[drone.id] != DroneState.RETURNING:
                recalls += 1
            previous[drone.id] = drone.state

    assert recalls > 0, "energy never bound -- the scenario tests nothing"
    assert recalls < 200
    assert all(d.state != DroneState.GROUNDED for d in sim.state.drones.values())


def test_no_idle_drone_is_stranded_below_a_sortie() -> None:
    """A drone that cannot afford a typical sortie docks instead of waiting.

    Without this, `energy_scarce` drones sat idle just above the return
    threshold -- too low for the sortie floor to admit any bid, too high to be
    recalled -- for a third of their idle time (Finding 12).
    """
    config = SimConfig(seed=3)
    config = replace(config, drones=replace(config.drones, drain_move=0.08, charge_rate=0.3))
    sim = Simulation(config)
    assert sim.dock_battery > config.safety.return_to_base_battery
    docked = 0
    for _ in range(3000):
        sim.tick()
        for drone in sim.state.drones.values():
            if drone.state == DroneState.IDLE and drone.current_task_id is None:
                assert drone.battery >= sim.dock_battery
        docked += sum(1 for e in sim.state.event_log if e.tick == sim.state.tick
                      and e.text.endswith("recharge"))
    assert docked > 0, "nobody needed to dock -- the scenario tests nothing"


def test_charging_drones_take_routine_work_only_once_topped_up() -> None:
    """Otherwise a docked drone re-bids after a few points of charge and flies
    home again almost at once: charging churn (Finding 19)."""
    config = SimConfig(seed=3)
    config = replace(config, drones=replace(config.drones, drain_move=0.08, charge_rate=0.3))
    sim = Simulation(config)
    floor = config.drones.min_battery_to_leave_charger
    left_charger = 0
    for _ in range(3000):
        charging = {d.id: d.battery for d in sim.state.drones.values()
                    if d.state == DroneState.CHARGING}
        sim.tick()
        for drone_id, battery in charging.items():
            drone = sim.state.drones[drone_id]
            if drone.current_task_id is None:
                continue
            task = sim.state.tasks[drone.current_task_id]
            if task.assigned_tick == sim.state.tick:
                left_charger += 1
                assert battery >= floor or sim._is_urgent(task)
    assert left_charger > 0, "no drone ever left the charger -- the test proves nothing"


def test_tasks_are_generated_from_uncertainty_not_events() -> None:
    """Active-sensing: no manager input, yet work appears purely from belief decay."""
    sim = run(1500)
    assert len(sim.state.tasks) > 0
    assert all(t.origin == "auto" for t in sim.state.tasks.values())


def test_completed_inspection_resets_asset_belief() -> None:
    sim = run(2000)
    inspected = [a for a in sim.state.assets.values() if a.last_inspected_tick is not None]
    assert inspected
    # Uncertainty regrows after inspection, so bound it by elapsed ticks rather
    # than expecting zero.
    for asset in inspected:
        elapsed = sim.state.tick - asset.last_inspected_tick
        assert asset.uncertainty <= asset.uncertainty_rate * elapsed + 1e-6


# -- manager interaction --------------------------------------------------


def test_manager_priority_raises_uncertainty_and_creates_tasks() -> None:
    sim = Simulation(SimConfig(seed=8))
    sim.run(200)

    target = next(iter(sim.state.assets.values()))
    target.uncertainty = 0.0  # simulate a just-inspected asset
    region = [(target.cell[0], target.cell[1])]

    touched = inject_region_priority(sim.state, sim.config.tasks, region, priority=5)
    assert target in touched
    assert target.uncertainty > 0.8  # additive injection works from zero

    sim.tick()
    tasks = [t for t in sim.state.tasks.values() if t.asset_id == target.id]
    assert any(t.priority == 5 and t.origin == "manager" for t in tasks)


def test_priority_reaches_a_saturated_low_criticality_asset() -> None:
    """Uncertainty already at 1.0 cannot rise, but the flag must still land.

    Such an asset sits below the generation threshold forever, so the priority
    bypass is the only way it ever gets a task (Finding 26).
    """
    sim = Simulation(SimConfig(seed=8))
    sim.run(100)
    target = next(iter(sim.state.assets.values()))
    target.criticality = 0.1
    target.uncertainty = 1.0
    for task in sim.state.tasks.values():
        if task.asset_id == target.id:
            task.status = TaskStatus.FAILED

    touched = inject_region_priority(
        sim.state, sim.config.tasks, [(target.cell[0], target.cell[1])], priority=3
    )
    assert target in touched

    sim.tick()
    tasks = [t for t in sim.state.tasks.values() if t.asset_id == target.id]
    assert any(t.priority == 3 and t.status != TaskStatus.FAILED for t in tasks)


def test_priority_is_consumed_once() -> None:
    """A pending priority must not keep re-tagging every future task."""
    sim = Simulation(SimConfig(seed=8))
    sim.run(100)
    target = next(iter(sim.state.assets.values()))
    inject_region_priority(
        sim.state, sim.config.tasks, [(target.cell[0], target.cell[1])], priority=4
    )
    sim.tick()
    assert target.id not in sim.state.pending_priority


def test_new_no_fly_zone_forces_replanning() -> None:
    """Drop a zone across live routes; drones must replan, not fly through it."""
    sim = Simulation(SimConfig(seed=4))
    sim.run(400)

    flying = [d for d in sim.state.drones.values() if d.state == DroneState.MOVING]
    assert flying, "expected drones in transit"
    revs_before = {d.id: d.path_rev for d in flying}

    mid = sim.config.grid.width // 2
    sim.grid.add_no_fly_zone(
        NoFlyZone(
            id="nfz-test",
            polygon_cells=[(mid, y) for y in range(sim.config.grid.height)],
            blocked_layers=[0],
            label="test wall",
        )
    )
    sim.tick()

    replanned = [d for d in flying if d.path_rev > revs_before[d.id]]
    assert replanned, "no drone replanned after the map changed"
    for drone in sim.state.drones.values():
        assert all(cell[0] != mid for cell in drone.path[drone.path_index :])


# -- observation seam -----------------------------------------------------


def test_observation_excludes_self_and_grounded_peers() -> None:
    sim = Simulation(SimConfig(seed=6))
    sim.run(100)
    subject = sim.state.drones["d-00"]
    sim.state.drones["d-01"].state = DroneState.GROUNDED

    obs = build_observation(sim.state, subject, sim.grid.revision)
    peer_ids = {p.drone_id for p in obs.peers}
    assert "d-00" not in peer_ids  # never observes itself
    assert "d-01" not in peer_ids  # grounded drones broadcast nothing


def test_observation_carries_no_privileged_state() -> None:
    """A policy must not be able to reach global state through its Observation."""
    sim = Simulation(SimConfig(seed=6))
    sim.run(50)
    obs = build_observation(sim.state, sim.state.drones["d-00"], sim.grid.revision)
    assert not hasattr(obs, "tasks")
    assert not hasattr(obs, "assets")
    assert not hasattr(obs, "grid")


def test_task_view_hides_assignment_details() -> None:
    sim = Simulation(SimConfig(seed=6))
    sim.run(300)
    tasks = list(sim.state.tasks.values())
    assert tasks
    view = task_view(tasks[0])
    assert not hasattr(view, "assigned_drone_id")
    assert not hasattr(view, "status")


# -- metrics --------------------------------------------------------------


def test_metrics_row_per_tick() -> None:
    sim = run(500)
    assert len(sim.metrics.rows) == 500
    assert sim.metrics.rows[-1]["tick"] == 500


def test_gini_bounds() -> None:
    assert gini([]) == 0.0
    assert gini([0.0, 0.0, 0.0]) == 0.0
    assert abs(gini([5.0, 5.0, 5.0, 5.0])) < 1e-9  # perfectly equal
    assert gini([0.0, 0.0, 0.0, 20.0]) > 0.6  # one drone does everything


def test_summary_is_json_serialisable() -> None:
    import json

    sim = run(400)
    summary = sim.metrics.summarise(sim.state, sim.config, "fixed")
    json.loads(json.dumps(summary))  # must not raise
    assert summary["ticks"] == 400


def test_weather_is_reproducible_and_bounded() -> None:
    a = [r["wind_speed"] for r in run(400, seed=21).metrics.rows]
    b = [r["wind_speed"] for r in run(400, seed=21).metrics.rows]
    assert a == b
    assert all(w >= 0.0 for w in a)
    assert np.std(a) > 0.0  # it actually varies


def test_paused_simulation_does_not_advance() -> None:
    sim = Simulation(SimConfig(seed=9))
    sim.run(100)
    snapshot = (sim.state.tick, [d.pos for d in sim.state.drones.values()])
    sim.state.paused = True
    sim.run(50)
    assert sim.state.tick == snapshot[0]
    assert [d.pos for d in sim.state.drones.values()] == snapshot[1]


def test_scales_down_to_a_small_world() -> None:
    """Cheap smoke test that nothing assumes the default 200x200 / 60 assets."""
    sim = Simulation(SimConfig(seed=2, assets=AssetConfig(count=5)))
    sim.run(300)
    assert len(sim.state.assets) == 5
