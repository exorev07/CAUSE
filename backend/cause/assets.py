"""Active-sensing belief dynamics over infrastructure assets.

This is the information-value framing from Initial-Plan.md: criticality is not
purely reactive to detected anomalies, it is driven by how stale our knowledge
of an asset has become. Uncertainty grows every tick and is reset by inspection.

THE ONE MECHANISM: every information source -- a sensor detection, a peer-drone
report, or a manager flagging a region -- goes through inject_information().
There is deliberately no separate "manager override" path. A multiplier-based
priority would fail on a just-inspected asset (priority x ~0 ~= 0), which is
exactly the trap the design doc identifies; additive injection does not.
"""

from __future__ import annotations

import numpy as np

from .config import AssetConfig, GridConfig
from .grid import Grid
from .types import Asset, AssetType

# Relative importance by asset class. A substation outage matters more than a
# single building, so it earns attention at lower uncertainty.
_CRITICALITY_BY_TYPE: dict[AssetType, tuple[float, float]] = {
    AssetType.SUBSTATION: (0.75, 1.00),
    AssetType.POWERLINE: (0.55, 0.85),
    AssetType.BRIDGE: (0.50, 0.80),
    AssetType.BUILDING: (0.25, 0.60),
}

_TYPE_WEIGHTS: dict[AssetType, float] = {
    AssetType.BUILDING: 0.45,
    AssetType.POWERLINE: 0.25,
    AssetType.SUBSTATION: 0.15,
    AssetType.BRIDGE: 0.15,
}


def info_value(asset: Asset) -> float:
    """How much is learnable by inspecting this asset right now.

    criticality x uncertainty. Zero when we just looked (nothing to learn) and
    zero for an unimportant asset (not worth learning), which is the behaviour
    we want from a single expression.
    """
    return asset.criticality * asset.uncertainty


def inject_information(asset: Asset, magnitude: float) -> float:
    """Raise an asset's uncertainty because new information arrived.

    The single entry point for sensors, peer reports and manager priority alike.
    Returns the actual delta applied (clamped), so callers can log it.
    """
    before = asset.uncertainty
    asset.uncertainty = min(1.0, asset.uncertainty + max(0.0, magnitude))
    return asset.uncertainty - before


def grow_uncertainty(asset: Asset, dt: float) -> None:
    """Advance one asset's belief decay by one tick."""
    asset.uncertainty = min(1.0, asset.uncertainty + asset.uncertainty_rate * dt)


def record_inspection(asset: Asset, tick: int) -> float:
    """Reset belief after a completed inspection. Returns uncertainty resolved.

    The return value is the reward signal for the RL phase: how much genuine
    information this inspection bought.
    """
    resolved = asset.uncertainty
    asset.uncertainty = 0.0
    asset.last_inspected_tick = tick
    return resolved


def generate_assets(
    rng: np.random.Generator,
    grid: Grid,
    asset_config: AssetConfig,
    grid_config: GridConfig,
) -> dict[str, Asset]:
    """Scatter assets across free cells.

    All randomness flows through the passed-in generator so a seed fully
    determines the asset population -- a hard requirement for the experiment
    campaign, where runs must differ only in the variable under test.
    """
    types = list(_TYPE_WEIGHTS.keys())
    weights = np.array([_TYPE_WEIGHTS[t] for t in types])
    weights = weights / weights.sum()

    assets: dict[str, Asset] = {}
    attempts = 0
    max_attempts = asset_config.count * 50

    while len(assets) < asset_config.count and attempts < max_attempts:
        attempts += 1
        x = int(rng.integers(2, grid_config.width - 2))
        y = int(rng.integers(2, grid_config.height - 2))
        cell = (x, y, 0)

        # Assets sit on inspectable ground; a drone has to be able to reach one.
        if grid.is_blocked(cell):
            continue
        if any(a.cell == cell for a in assets.values()):
            continue

        asset_type = types[int(rng.choice(len(types), p=weights))]
        lo, hi = _CRITICALITY_BY_TYPE[asset_type]

        asset_id = f"asset-{len(assets):03d}"
        assets[asset_id] = Asset(
            id=asset_id,
            type=asset_type,
            cell=cell,
            criticality=float(rng.uniform(lo, hi)),
            uncertainty=float(rng.uniform(0.0, asset_config.initial_uncertainty_max)),
            uncertainty_rate=float(
                rng.uniform(asset_config.uncertainty_rate_min, asset_config.uncertainty_rate_max)
            ),
            requires_close_inspection=bool(
                rng.random() < asset_config.close_inspection_fraction
            ),
        )

    return assets
