"""Trust (ADR 0012): latent defects, fallible inspections, cross-checks, alerts.

The guarantees the paper leans on: with trust off nothing changes, trust's own
randomness never touches the shared stream, faulty drones really produce false
clears, cross-checks are independent, and the fleet flags faulty drones far
more often than healthy ones.
"""

from __future__ import annotations

from dataclasses import replace

from cause import trust
from cause.config import AnomalyConfig, SimConfig, TrustConfig
from cause.sim import Simulation, build_policy
from cause.types import TaskStatus


def with_trust(seed: int = 4, **fields) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(config, trust=replace(TrustConfig(), **fields))


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


FULL = dict(defect_rate=0.02, faulty_drones=2, crosscheck_share=0.5, update_trust=True)


# -- off by default -----------------------------------------------------------


def test_trust_is_off_by_default() -> None:
    sim = Simulation(SimConfig(seed=2))
    sim.run(800)
    summary = summary_of(sim)
    assert summary["defects"] == 0
    assert summary["maintenance_alerts"] == 0
    assert summary["verification_tasks"] == 0
    assert all(d.trust == 1.0 for d in sim.state.drones.values())


def test_trust_draws_nothing_from_the_shared_stream() -> None:
    """Defects, faults and sensing have their own streams: the anomaly stream
    and weather are identical with trust fully on or fully off (ADR 0007)."""
    base = replace(SimConfig(seed=7), anomalies=AnomalyConfig(rate=0.02))
    on = replace(base, trust=replace(TrustConfig(), **FULL, maintenance_pull=True))
    runs = []
    for config in (base, on):
        sim = Simulation(config)
        sim.run(1500)
        runs.append(sim)
    assert [(a.asset_id, a.tick) for a in runs[0].state.anomalies] == [
        (a.asset_id, a.tick) for a in runs[1].state.anomalies
    ]
    assert [r["wind_speed"] for r in runs[0].metrics.rows] == [
        r["wind_speed"] for r in runs[1].metrics.rows
    ]
    assert runs[1].state.defects, "no defects appeared -- the test proves nothing"


# -- sensing -------------------------------------------------------------------


def test_faulty_drones_produce_false_clears() -> None:
    healthy = Simulation(with_trust(defect_rate=0.02))
    faulty = Simulation(
        with_trust(defect_rate=0.02, faulty_drones=4, fault_onset_min=1, fault_onset_max=2)
    )
    healthy.run(3000)
    faulty.run(3000)
    h, f = summary_of(healthy), summary_of(faulty)
    assert h["defects"] > 20
    assert f["false_clears"] > 2 * max(1, h["false_clears"])


def test_settle_needs_a_majority_and_ignores_unanimous_clears() -> None:
    assert trust.settle([("a", True)]) is None
    assert trust.settle([("a", True), ("b", False)]) is None  # needs a tie-breaker
    assert trust.settle([("a", True), ("b", True)]) == {"a": True, "b": True}
    assert trust.settle([("a", False), ("b", False)]) == {}  # says nothing about anyone
    assert trust.settle([("a", True), ("b", False), ("c", True)]) == {
        "a": True,
        "b": False,
        "c": True,
    }


# -- cross-checks ----------------------------------------------------------------


def test_verification_is_done_by_a_different_drone() -> None:
    sim = Simulation(with_trust(**FULL))
    sim.run(2500)
    verify = [t for t in sim.state.tasks.values() if t.origin == "verify"]
    assert verify, "no cross-check was requested"
    done = [t for t in verify if t.status == TaskStatus.DONE]
    assert done
    for task in done:
        assert task.assigned_drone_id not in task.exclude_drones


def test_crosscheck_choice_is_a_stable_hash() -> None:
    config = TrustConfig(crosscheck_share=0.3)
    picks = [trust.should_crosscheck(1, f"task-{i:05d}", config) for i in range(2000)]
    assert picks == [trust.should_crosscheck(1, f"task-{i:05d}", config) for i in range(2000)]
    assert 0.25 < sum(picks) / len(picks) < 0.35
    assert not trust.should_crosscheck(1, "task-00001", TrustConfig(crosscheck_share=0.0))


# -- trust and alerts ---------------------------------------------------------------


def test_faulty_drones_lose_trust_and_get_flagged() -> None:
    config = with_trust(**FULL, fault_onset_min=200, fault_onset_max=400)
    sim = Simulation(config, policy=build_policy("urgency", config))
    sim.run(4000)
    faulty = set(sim.state.fault_onsets)
    healthy = set(sim.state.drones) - faulty
    flagged = {a.drone_id for a in sim.state.maintenance_alerts}
    assert flagged & faulty, "no faulty drone was ever flagged"

    def mean_trust(ids: set[str]) -> float:
        return sum(sim.state.drones[d].trust for d in ids) / len(ids)

    assert mean_trust(faulty) < mean_trust(healthy)
    summary = summary_of(sim)
    assert summary["faulty_flagged"] >= 1
    assert summary["mean_time_to_flag_ticks"] is not None


def test_scores_stay_put_without_trust_updates() -> None:
    sim = Simulation(with_trust(defect_rate=0.02, faulty_drones=2, crosscheck_share=0.5))
    sim.run(2500)
    assert summary_of(sim)["verification_tasks"] > 0
    assert all(d.trust == 1.0 for d in sim.state.drones.values())
    assert not sim.state.maintenance_alerts


def test_maintenance_pull_withdraws_and_restores_a_drone() -> None:
    config = with_trust(**FULL, maintenance_pull=True, fault_onset_min=200, fault_onset_max=400)
    sim = Simulation(config, policy=build_policy("urgency", config))
    serviced: set[str] = set()
    for _ in range(4000):
        withdrawn = {d.id for d in sim.state.drones.values() if d.in_service_until is not None}
        # Service that ends on the coming tick ends before its auction, so that
        # drone may bid again; every other withdrawn drone must not.
        still_out = {
            d.id
            for d in sim.state.drones.values()
            if d.in_service_until is not None and d.in_service_until > sim.state.tick + 1
        }
        sim.tick()
        serviced |= withdrawn
        for drone_id in still_out:
            # A drone out for servicing never wins new work.
            assert not any(
                t.assigned_drone_id == drone_id and t.assigned_tick == sim.state.tick
                for t in sim.state.tasks.values()
            )
    assert serviced, "nobody was withdrawn for servicing"
    back = [d for d in serviced if sim.state.drones[d].in_service_until is None]
    assert back, "no drone finished servicing"
    for drone_id in back:
        # Serviced drones return healthy unless a fresh fault began later.
        assert sim.state.drones[drone_id].faulty_since is None
