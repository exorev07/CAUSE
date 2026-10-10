"""Where idle drones wait: executing the options an `IdlePolicy` chooses.

The policy picks an option (`bidding/idle.py`); this module turns it into a
staging cell. Keeping target selection in the simulation, not the policy, is
what keeps the learned action space a handful of options instead of map
coordinates (ADR 0009).
"""

from __future__ import annotations

import math

from .config import SimConfig
from .planner import octile_distance
from .tasks import _has_live_task
from .types import Asset, Cell, Drone, SimState

# Closer than this to a staging cell already counts as being there. Saves a
# replan for a few cells of travel that would not change who wins the next task.
ARRIVED_CELLS = 3.0


def anticipate_target(
    state: SimState, drone: Drone, config: SimConfig, taken: set[Cell]
) -> Asset | None:
    """The asset this drone should wait at, or None to stay put.

    Picks the asset whose next task is expected soonest, counting the trip: a
    drone cannot be useful anywhere before it gets there, so an asset is scored
    by whichever comes later, its task or the drone. Assets that already have
    work outstanding, or another drone waiting at them, are skipped.
    """
    threshold = config.tasks.generation_threshold
    best: Asset | None = None
    best_score = math.inf
    for asset in state.assets.values():
        if asset.cell in taken or _has_live_task(state, asset.id):
            continue
        # Fully uncertain and still under the threshold: routine decay alone
        # never makes this asset a task, so there is nothing to wait for.
        if asset.criticality < threshold:
            continue
        gap = threshold - asset.criticality * asset.uncertainty
        rate = asset.criticality * asset.uncertainty_rate
        eta = gap / rate if rate > 0 else math.inf
        score = max(eta, octile_distance(drone.cell, asset.cell) / config.drones.speed)
        if score < best_score:
            best, best_score = asset, score
    return best


def already_there(drone: Drone, cell: Cell) -> bool:
    return octile_distance(drone.cell, cell) < ARRIVED_CELLS
