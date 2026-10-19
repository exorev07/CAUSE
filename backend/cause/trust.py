"""Trust: latent defects, fallible inspections, cross-checks and drone health (ADR 0012).

Inspections were perfect until now. Here an asset can carry a hidden *defect*
that only an inspection finds, and a *faulty* drone's degraded sensor usually
misses it while still reporting the asset as inspected: a false clear. The fleet
cannot see faults directly; it can only compare independent inspections of the
same asset and notice that one drone keeps disagreeing with the others.

Two sensing models (`TrustConfig.sensing`): "binary" yes/no defect reports
(`inspect`, `settle`) and "reading", a measured condition value (`read`,
`settle_readings`; ADR 0012 section 9). Binary is the default only so earlier
runs reproduce; it cannot identify faulty drones (Finding 23).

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
from .types import (
    DefectRecord,
    Drone,
    Event,
    EventKind,
    MaintenanceRecord,
    MaintenanceState,
    SimState,
)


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


def defect_magnitude(seed: int, defect: DefectRecord) -> float:
    """How severe a defect really is, in [0.3, 0.6].

    A stable hash, not a draw, so it is fixed when the defect appears whatever
    the policy does and costs the defect stream nothing.
    """
    return 0.3 + 0.3 * _stable_unit(str(seed), defect.asset_id, str(defect.tick))


def read(
    state: SimState,
    drone: Drone,
    asset_id: str,
    rng: np.random.Generator,
    config: TrustConfig,
    seed: int,
) -> float:
    """The condition value this drone measures (0 = sound).

    A healthy sensor reads the truth with small noise. A degraded one reads low
    and noisy on *every* asset, so a cross-check exposes it whether or not a
    defect is present -- the property yes/no reports lacked (Finding 23).
    """
    defect = open_defect(state, asset_id)
    truth = defect_magnitude(seed, defect) if defect is not None else 0.0
    if drone.faulty_since is not None:
        reading = truth + config.reading_bias_faulty + rng.normal(0.0, config.reading_sd_faulty)
    else:
        reading = truth + rng.normal(0.0, config.reading_sd_healthy)
    reading = float(reading)
    if defect is not None:
        if reading > config.report_above:
            if defect.found_tick is None:
                defect.found_tick = state.tick
        else:
            defect.false_clears += 1
    return reading


def should_crosscheck(
    seed: int, task_id: str, config: TrustConfig, drone: Drone | None = None
) -> bool:
    """Whether this inspection gets an independent second opinion.

    A suspect (or, for the ceiling, a truly faulty) inspector raises the share,
    but against the same hash, so the uniform picks stay a subset and a fault
    that begins after a clean record is still caught by the base audit.
    """
    share = config.crosscheck_share
    if drone is not None:
        if config.crosscheck_oracle and drone.faulty_since is not None:
            return True
        if config.suspect_share > 0.0 and drone.trust < config.suspect_below:
            share = max(share, config.suspect_share)
    return share > 0.0 and _stable_unit(str(seed), task_id) < share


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


def settle_readings(
    reports: list[tuple[str, float]], config: TrustConfig
) -> dict[str, bool] | None:
    """Who agreed, by measured value, or None while undecided.

    Two readings within `agree_within` settle it and both drones agreed; two
    that differ need a third, and then each drone agreed if it lies within
    `agree_within` of the median. Unlike yes/no reports, agreeing on "sound"
    is informative: a degraded sensor rarely matches a healthy one either way.
    """
    values = [value for _, value in reports]
    if len(values) < 2:
        return None
    if len(values) == 2:
        if abs(values[0] - values[1]) <= config.agree_within:
            return {drone_id: True for drone_id, _ in reports}
        return None
    median = float(np.median(values))
    return {drone_id: abs(value - median) <= config.agree_within for drone_id, value in reports}


def update_trust(drone: Drone, agreed: bool, config: TrustConfig) -> None:
    """EWMA toward 1 on agreement, toward 0 on being outvoted."""
    target = 1.0 if agreed else 0.0
    drone.trust = (1.0 - config.ewma_alpha) * drone.trust + config.ewma_alpha * target


def maintenance_state(drone: Drone) -> MaintenanceState:
    """The dashboard badge. Being in service outranks the alert that caused it."""
    if drone.in_service_until is not None:
        return MaintenanceState.IN_SERVICE
    return MaintenanceState.ALERTED if drone.alert_open else MaintenanceState.OK


def raise_alert(state: SimState, drone: Drone) -> None:
    """Tell the manager this drone likely needs servicing."""
    drone.alert_open = True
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
