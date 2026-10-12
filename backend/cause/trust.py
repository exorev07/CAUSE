"""Trust: latent defects, fallible inspections, cross-checks and drone health (ADR 0012).

Inspections were perfect until now. Here an asset can carry a hidden *defect*
that only an inspection finds, and a *faulty* drone's degraded sensor usually
misses it while still reporting the asset as inspected: a false clear. The fleet
cannot see faults directly; it can only compare independent inspections of the
same asset and notice that one drone keeps disagreeing with the others.

Randomness: defects and sensing outcomes come from their own generators, seeded
from the run seed (`Simulation.defect_rng`, `sense_rng`). Which drone inspects
what depends on the policy, so drawing these from the main stream would put each
policy in a different world (ADR 0007). Which inspections are cross-checked is
a stable hash, not a draw at all.
"""

from __future__ import annotations

import hashlib

import numpy as np

from .config import TrustConfig
from .types import DefectRecord, Drone, Event, EventKind, MaintenanceRecord, SimState


def _stable_unit(*parts: str) -> float:
    digest = hashlib.blake2b("\x00".join(parts).encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big") / float(1 << 64)


# -- defects ------------------------------------------------------------------


def spawn_defect(state: SimState, rng: np.random.Generator, config: TrustConfig) -> None:
    """Maybe give one asset a hidden defect this tick."""
    if config.defect_rate <= 0.0 or not state.assets:
        return
    if rng.random() >= config.defect_rate:
        return
    asset_ids = sorted(state.assets)
    asset = state.assets[asset_ids[int(rng.integers(len(asset_ids)))]]
    if open_defect(state, asset.id) is not None:
        return  # already broken; a second defect would be invisible anyway
    state.defects.append(
        DefectRecord(asset_id=asset.id, tick=state.tick, criticality=asset.criticality)
    )


def open_defect(state: SimState, asset_id: str) -> DefectRecord | None:
    """The asset's unrepaired defect, if it has one."""
    for record in state.defects:
        if record.asset_id == asset_id and not record.repaired:
            return record
    return None


def inspect(
    state: SimState,
    drone: Drone,
    asset_id: str,
    rng: np.random.Generator,
    config: TrustConfig,
) -> bool:
    """What this drone reports: True if it saw a defect.

    A sensor misses defects but never invents one, so with no defect present the
    report is "clear" and nothing is drawn. A miss is a false clear: the
    inspection still resets the fleet's belief about the asset.
    """
    defect = open_defect(state, asset_id)
    if defect is None:
        return False
    p_detect = config.detect_faulty if drone.faulty_since is not None else config.detect_healthy
    if rng.random() < p_detect:
        if defect.found_tick is None:
            defect.found_tick = state.tick
        return True
    defect.false_clears += 1
    return False


def should_crosscheck(seed: int, task_id: str, config: TrustConfig) -> bool:
    """Whether this inspection gets an independent second opinion."""
    return config.crosscheck_share > 0.0 and (
        _stable_unit(str(seed), task_id) < config.crosscheck_share
    )


# -- cross-checks and the trust score -------------------------------------------


def settle(reports: list[tuple[str, bool]]) -> dict[str, bool] | None:
    """Who agreed with the majority, or None while undecided.

    Two matching reports settle it; two that disagree need a third. Returns
    `{drone_id: agreed_with_majority}`. A unanimous "clear" settles the check but
    says nothing about anyone (faulty sensors also report clear), so it maps to
    an empty dict: no score moves.
    """
    seen = [saw for _, saw in reports]
    if len(reports) < 2 or (len(reports) == 2 and seen[0] != seen[1]):
        return None
    majority = sum(seen) * 2 > len(seen)
    if not majority and not any(seen):
        return {}
    return {drone_id: saw == majority for drone_id, saw in reports}


def update_trust(drone: Drone, agreed: bool, config: TrustConfig) -> None:
    """EWMA toward 1 on agreement, toward 0 on being outvoted."""
    target = 1.0 if agreed else 0.0
    drone.trust = (1.0 - config.ewma_alpha) * drone.trust + config.ewma_alpha * target


def raise_alert(state: SimState, drone: Drone) -> None:
    """Tell the manager this drone likely needs servicing."""
    state.maintenance_alerts.append(
        MaintenanceRecord(
            drone_id=drone.id, tick=state.tick, faulty=drone.faulty_since is not None
        )
    )
    state.event_log.append(
        Event(
            tick=state.tick,
            kind=EventKind.MAINTENANCE_ALERT,
            text=f"{drone.id} trust {drone.trust:.2f}: inspections disagree with peers, "
            "service recommended",
            severity="warning",
        )
    )
