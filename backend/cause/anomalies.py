"""Seeded anomaly events: the source of heterogeneous task value.

An anomaly is new information that one asset may be in trouble, so it enters
through `assets.inject_information()` like a manager priority or sensor report,
and ordinary task generation picks it up. There is no separate task path.

Randomness comes from the simulation's shared generator during the environment
step. Policies draw nothing (ADR 0007), so the anomaly sequence is identical for
every policy at a given seed. At `rate == 0` nothing is drawn at all, which keeps
runs without anomalies bit-identical to before this module existed (ADR 0008).
"""

from __future__ import annotations

import numpy as np

from .assets import inject_information
from .config import AnomalyConfig
from .types import AnomalyRecord, Asset, Event, EventKind, SimState


def spawn(
    state: SimState, rng: np.random.Generator, config: AnomalyConfig
) -> AnomalyRecord | None:
    """Maybe raise one anomaly this tick. Returns it, or None."""
    if config.rate <= 0.0 or not state.assets:
        return None
    if rng.random() >= config.rate:
        return None

    # Sorted so the choice depends on the seed, not on dict insertion history.
    asset_ids = sorted(state.assets)
    asset = state.assets[asset_ids[int(rng.integers(len(asset_ids)))]]
    magnitude = float(rng.uniform(config.magnitude_min, config.magnitude_max))
    record = raise_anomaly(state, asset, magnitude)
    state.event_log.append(
        Event(
            tick=state.tick,
            kind=EventKind.ANOMALY_DETECTED,
            text=f"anomaly at {asset.id} (+{magnitude:.2f} uncertainty)",
            severity="warning",
        )
    )
    return record


def raise_anomaly(state: SimState, asset: Asset, magnitude: float) -> AnomalyRecord:
    """Record an alert on one asset and inject its uncertainty. Draws nothing.

    Shared by the seeded spawner and the dashboard's shock button, so a manager
    shock is the same kind of event the experiments measure.
    """
    inject_information(asset, magnitude)
    record = AnomalyRecord(
        asset_id=asset.id,
        tick=state.tick,
        magnitude=magnitude,
        criticality=asset.criticality,
    )
    state.anomalies.append(record)
    return record


def is_open(state: SimState, asset_id: str) -> bool:
    """Whether this asset has an anomaly alert nobody has answered yet.

    This, not a value cut-off, is what makes a task urgent (ADR 0011): a routine
    task that waits long enough also gains value, and treating it as urgent
    made preemption churn.
    """
    return any(r.asset_id == asset_id and r.resolved_tick is None for r in state.anomalies)


def severity(record: AnomalyRecord) -> float:
    """Uncertainty injected times what the asset is worth: the alert's info value.

    Both factors are on the alert itself, so a ground station knows it the moment
    the alert arrives, before any drone has looked.
    """
    return record.magnitude * record.criticality


def open_severity(state: SimState, asset_id: str) -> float:
    """The most severe unanswered anomaly on this asset, or 0.0 if there is none."""
    return max(
        (
            severity(r)
            for r in state.anomalies
            if r.asset_id == asset_id and r.resolved_tick is None
        ),
        default=0.0,
    )


def resolve(state: SimState, asset_id: str, tick: int) -> None:
    """An inspection of this asset answers every anomaly still open on it.

    `tick` is when the inspection happened. A report delivered late (ADR 0013)
    cannot answer an anomaly raised after the inspection it carries.
    """
    for record in state.anomalies:
        if record.asset_id == asset_id and record.resolved_tick is None and record.tick <= tick:
            record.resolved_tick = tick
