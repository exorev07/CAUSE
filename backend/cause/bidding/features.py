"""Feature extraction shared by every bid policy.

The fixed formula and the learned policy (Step 7) consume the *same* features.
That is deliberate: by the time PPO runs in November, this feature space will
have been exercised for two months of simulation, so a bad observation design
surfaces now rather than during training.

All features are normalised to roughly [0, 1] (or [-1, 1] where signed). RL
training is sensitive to input scale, and `VecNormalize` works better starting
from sane ranges. Keep FEATURE_NAMES and `encode()` in lockstep -- the ordering is
the contract between this module and a trained model's weights.
"""

from __future__ import annotations

import numpy as np

from .policy import BidContext

# Scale constants. Not tunables: changing one invalidates every trained model,
# so they live here rather than in SimConfig.
_MAX_PATH_COST = 300.0  # ~1.5x the diagonal of a 200x200 grid
_MAX_PATH_LENGTH = 300.0
_MAX_OPEN_TASKS = 60.0
_MAX_PEERS = 10.0
_MAX_WIND = 25.0
_MAX_TASK_AGE = 1200.0

FEATURE_NAMES: tuple[str, ...] = (
    # -- self state
    "battery",
    "trust",
    "bundle_size",
    # -- the task on offer
    "info_value",
    "priority",
    "requires_close_inspection",
    "task_age",
    # -- route
    "path_cost",
    "path_length",
    "reachable",
    # -- competition and congestion: the drone's read on whether it will win
    "peers_in_range",
    "nearest_peer_distance",
    "peers_closer_to_task",
    "mean_peer_battery",
    # -- fleet context
    "open_task_count",
    "fleet_mean_battery",
    "battery_vs_fleet",
    # -- environment
    "wind_speed",
    "distance_from_base",
)

FEATURE_DIM = len(FEATURE_NAMES)


def _clip01(value: float) -> float:
    return float(min(1.0, max(0.0, value)))


def _distance(
    a: tuple[float, float, int],
    b: tuple[float, float, int] | tuple[int, int, int],
) -> float:
    return float(np.hypot(a[0] - b[0], a[1] - b[1]))


def encode(ctx: BidContext) -> np.ndarray:
    """BidContext -> fixed-length float32 vector.

    Fixed-length regardless of how many tasks or peers exist, which is what keeps
    the RL observation space stable. Per-candidate scoring (one task at a time)
    rather than "pick from N tasks" is the design choice that makes this possible.
    """
    obs = ctx.observation
    task = ctx.task

    peer_distances = [_distance(obs.self_pos, p.pos) for p in obs.peers]
    own_distance_to_task = _distance(obs.self_pos, task.cell)

    # How many peers sit closer to this task than we do -- a cheap proxy for
    # "am I likely to be outbid", learnable without seeing others' bids.
    peers_closer = sum(
        1 for p in obs.peers if _distance(p.pos, task.cell) < own_distance_to_task
    )

    nearest_peer = min(peer_distances) if peer_distances else _MAX_PATH_COST
    mean_peer_battery = (
        float(np.mean([p.battery for p in obs.peers])) if obs.peers else obs.self_battery
    )

    values = (
        # -- self
        _clip01(obs.self_battery / 100.0),
        _clip01(obs.self_trust),
        _clip01(obs.self_bundle_size / 5.0),
        # -- task
        _clip01(task.info_value),
        _clip01(task.priority / 5.0),
        1.0 if task.requires_close_inspection else 0.0,
        _clip01((obs.tick - task.created_tick) / _MAX_TASK_AGE),
        # -- route
        _clip01(ctx.path_cost / _MAX_PATH_COST),
        _clip01(ctx.path_length / _MAX_PATH_LENGTH),
        1.0 if ctx.reachable else 0.0,
        # -- competition
        _clip01(len(obs.peers) / _MAX_PEERS),
        _clip01(nearest_peer / _MAX_PATH_COST),
        _clip01(peers_closer / _MAX_PEERS),
        _clip01(mean_peer_battery / 100.0),
        # -- fleet
        _clip01(obs.open_task_count / _MAX_OPEN_TASKS),
        _clip01(obs.fleet_mean_battery / 100.0),
        # Signed: am I fitter or weaker than the fleet average? Drives load
        # balancing without needing an explicit fairness term.
        float(np.clip((obs.self_battery - obs.fleet_mean_battery) / 100.0, -1.0, 1.0)),
        # -- environment
        _clip01(obs.wind_speed / _MAX_WIND),
        _clip01(_distance(obs.self_pos, obs.home_base) / _MAX_PATH_COST),
    )

    assert len(values) == FEATURE_DIM, "FEATURE_NAMES and encode() are out of sync"
    return np.asarray(values, dtype=np.float32)


def describe(vector: np.ndarray) -> dict[str, float]:
    """Pair a feature vector with its names. For debugging and the paper."""
    return dict(zip(FEATURE_NAMES, (float(v) for v in vector), strict=True))
