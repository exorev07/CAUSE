"""Active-sensing belief dynamics: uncertainty must grow monotonically, reset on
inspection, clamp to [0,1], and be fully determined by the seed."""

from __future__ import annotations

import numpy as np
from cause.assets import (
    generate_assets,
    grow_uncertainty,
    info_value,
    inject_information,
    record_inspection,
)
from cause.config import AssetConfig, GridConfig
from cause.grid import Grid
from cause.types import Asset, AssetType


def make_asset(uncertainty: float = 0.0, rate: float = 0.01, criticality: float = 0.5) -> Asset:
    return Asset(
        id="asset-000",
        type=AssetType.SUBSTATION,
        cell=(5, 5, 0),
        criticality=criticality,
        uncertainty=uncertainty,
        uncertainty_rate=rate,
    )


def test_uncertainty_grows_monotonically() -> None:
    asset = make_asset()
    seen = [asset.uncertainty]
    for _ in range(20):
        grow_uncertainty(asset, dt=1.0)
        seen.append(asset.uncertainty)
    # strict=False is deliberate: seen[1:] is one shorter by construction.
    assert all(b >= a for a, b in zip(seen, seen[1:], strict=False))
    assert asset.uncertainty > 0.0


def test_uncertainty_clamps_at_one() -> None:
    asset = make_asset(uncertainty=0.95, rate=0.5)
    for _ in range(10):
        grow_uncertainty(asset, dt=1.0)
    assert asset.uncertainty == 1.0


def test_inspection_resets_belief_and_returns_resolved_amount() -> None:
    asset = make_asset(uncertainty=0.8)
    resolved = record_inspection(asset, tick=100)
    assert resolved == 0.8  # this is the RL reward signal
    assert asset.uncertainty == 0.0
    assert asset.last_inspected_tick == 100


def test_info_value_is_criticality_times_uncertainty() -> None:
    assert info_value(make_asset(uncertainty=0.5, criticality=0.6)) == 0.3


def test_info_value_is_zero_right_after_inspection() -> None:
    asset = make_asset(uncertainty=0.9, criticality=1.0)
    record_inspection(asset, tick=1)
    assert info_value(asset) == 0.0


def test_inject_information_is_additive_and_clamped() -> None:
    asset = make_asset(uncertainty=0.5)
    assert abs(inject_information(asset, 0.2) - 0.2) < 1e-9
    assert abs(asset.uncertainty - 0.7) < 1e-9
    # Clamped, and reports only the delta actually applied.
    applied = inject_information(asset, 0.9)
    assert asset.uncertainty == 1.0
    assert abs(applied - 0.3) < 1e-9


def test_injection_works_on_a_just_inspected_asset() -> None:
    """The failure mode Initial-Plan.md calls out: a priority *multiplier* on a
    freshly inspected asset gives priority x ~0 ~= 0, so even max priority would
    do nothing. Additive injection must respond regardless of current belief."""
    asset = make_asset(uncertainty=0.0, criticality=0.9)
    assert info_value(asset) == 0.0
    inject_information(asset, 0.95)  # manager flags priority 5
    assert info_value(asset) > 0.8  # now genuinely urgent


def test_negative_injection_is_ignored() -> None:
    """Information arriving can only widen a belief gap, never silently close
    one -- closing it is what record_inspection is for."""
    asset = make_asset(uncertainty=0.4)
    assert inject_information(asset, -0.3) == 0.0
    assert asset.uncertainty == 0.4


def test_generate_assets_is_reproducible_from_seed() -> None:
    grid_config = GridConfig(width=50, height=50)
    asset_config = AssetConfig(count=25)

    def build() -> dict[str, Asset]:
        return generate_assets(
            np.random.default_rng(42), Grid(grid_config), asset_config, grid_config
        )

    a, b = build(), build()
    assert len(a) == 25
    assert [(k, v.cell, v.criticality, v.uncertainty_rate) for k, v in a.items()] == [
        (k, v.cell, v.criticality, v.uncertainty_rate) for k, v in b.items()
    ]


def test_generated_assets_are_reachable_and_distinct() -> None:
    grid_config = GridConfig(width=40, height=40)
    grid = Grid(grid_config)
    grid.add_obstacle_rect(10, 10, 20, 20)

    assets = generate_assets(np.random.default_rng(7), grid, AssetConfig(count=20), grid_config)
    cells = [a.cell for a in assets.values()]
    assert len(cells) == len(set(cells))  # no two assets share a cell
    assert all(grid.is_free(c) for c in cells)  # every asset is inspectable
