"""Anomaly events (ADR 0008).

The guarantees that matter for the paper are the comparability ones: at rate 0
the world is untouched, and at any rate every policy faces the same anomalies.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from cause import anomalies
from cause.config import AnomalyConfig, SimConfig
from cause.sim import Simulation, build_policy


def anomalous_config(seed: int = 7, rate: float = 0.02) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(config, anomalies=AnomalyConfig(rate=rate))


def test_zero_rate_draws_nothing_from_the_shared_stream() -> None:
    """Otherwise every pre-anomaly run would silently become irreproducible."""
    sim = Simulation(SimConfig(seed=3))
    before = sim.rng.bit_generator.state
    for _ in range(50):
        assert anomalies.spawn(sim.state, sim.rng, AnomalyConfig(rate=0.0)) is None
    assert sim.rng.bit_generator.state == before


def test_every_policy_faces_the_same_anomalies() -> None:
    """Policies draw no randomness, so the anomaly stream cannot depend on them."""
    sequences = []
    for name in ("nearest", "fixed", "arbitrary"):
        config = anomalous_config()
        sim = Simulation(config, policy=build_policy(name, config))
        sim.run(1500)
        sequences.append([(a.asset_id, a.tick, a.magnitude) for a in sim.state.anomalies])

    assert len(sequences[0]) > 10
    assert sequences[0] == sequences[1] == sequences[2]


def test_anomaly_raises_uncertainty_through_the_shared_door() -> None:
    sim = Simulation(SimConfig(seed=4))
    rng = np.random.default_rng(0)
    for asset in sim.state.assets.values():
        asset.uncertainty = 0.0

    record = anomalies.spawn(sim.state, rng, AnomalyConfig(rate=1.0))

    assert record is not None
    assert sim.state.assets[record.asset_id].uncertainty == record.magnitude
    assert 0.4 <= record.magnitude <= 0.9


def test_inspection_resolves_open_anomalies() -> None:
    config = anomalous_config(rate=0.03)
    sim = Simulation(config)
    sim.run(3000)

    answered = [a for a in sim.state.anomalies if a.resolved_tick is not None]
    assert answered, "no anomaly was ever answered"
    for record in answered:
        assert record.resolved_tick >= record.tick
        inspected = sim.state.assets[record.asset_id].last_inspected_tick
        assert inspected is not None and inspected >= record.resolved_tick


def test_summary_reports_none_rather_than_zero_without_anomalies() -> None:
    """A response time of 0 would read as 'instant'; no data must look like no data."""
    sim = Simulation(SimConfig(seed=2))
    sim.run(200)
    summary = sim.metrics.summarise(sim.state, sim.config, "fixed")
    assert summary["anomalies"] == 0
    assert summary["mean_anomaly_response_ticks"] is None
    assert summary["weighted_anomaly_response_ticks"] is None
