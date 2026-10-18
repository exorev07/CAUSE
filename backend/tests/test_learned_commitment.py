"""The PPO commitment check (ADR 0015): env, features and the exported actor.

What the result leans on: the env runs the same world the harness evaluates
in, the split tick is the tick, the learned policy is deterministic and needs
no torch, and the speed-ups behind the training budget changed nothing.
"""

from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from cause.bidding.commitment import (
    ACTIONS,
    FEATURES,
    NO_COMMITMENT,
    CommitmentContext,
    EnergySwitchPolicy,
    LearnedCommitmentPolicy,
    commitment_features,
)
from cause.bidding.idle import FleetEnergy
from cause.config import AnomalyConfig, SimConfig
from cause.grid import Grid
from cause.sim import Simulation, build_commitment_policy, build_policy
from cause.types import NoFlyZone

_REPO_ROOT = Path(__file__).resolve().parents[2]


def loaded(seed: int = 3) -> SimConfig:
    config = SimConfig(seed=seed)
    return replace(
        config,
        assets=replace(config.assets, count=110, uncertainty_rate_max=0.0040),
        anomalies=AnomalyConfig(rate=0.01),
    )


def summary_of(sim: Simulation) -> dict:
    summary = sim.metrics.summarise(sim.state, sim.config, "x")
    summary.pop("run_id")
    return summary


def context(drones_scale: int = 1, **fleet) -> CommitmentContext:
    energy = {
        "mean_battery": 70.0, "min_battery": 40.0, "charging": 2 * drones_scale,
        "ticks_since_recall": 300, "drain_per_tick": 0.1 * drones_scale,
        "recharges_recent": 3 * drones_scale, **fleet,
    }
    return CommitmentContext(
        tick=26, fleet=FleetEnergy(**energy), open_tasks=8 * drones_scale,
        open_urgent=1, idle_drones=3 * drones_scale, recharges_recent=3 * drones_scale,
    )


def save_weights(path: Path, layers: list[tuple[np.ndarray, np.ndarray]],
                 features: tuple[str, ...] = FEATURES) -> Path:
    arrays = {"features": np.array(features), "layers": np.array(len(layers))}
    for i, (w, b) in enumerate(layers):
        arrays[f"w{i}"], arrays[f"b{i}"] = w, b
    np.savez(path, **arrays)
    return path


def random_layers(seed: int = 0) -> list[tuple[np.ndarray, np.ndarray]]:
    rng = np.random.default_rng(seed)
    sizes = [len(FEATURES), 16, 16, len(ACTIONS)]
    shapes = zip(sizes, sizes[1:], strict=False)
    return [(rng.normal(size=(o, i)), rng.normal(size=o)) for i, o in shapes]


# -- the split tick is the tick ----------------------------------------------


def test_split_tick_reproduces_tick() -> None:
    config = loaded()
    a = Simulation(config, policy=build_policy("urgency", config),
                   commitment_policy=EnergySwitchPolicy())
    b = Simulation(config, policy=build_policy("urgency", config))
    switch = EnergySwitchPolicy()
    a.run(600)
    for _ in range(600):
        b.begin_tick()
        ctx = b.commitment_context()
        if ctx is not None:
            b.commitment = switch.decide(ctx)
        b.finish_tick()
    assert a.metrics.rows == b.metrics.rows
    assert summary_of(a) == summary_of(b)


# -- the action table and the features ----------------------------------------


def test_actions_are_the_six_settings_with_the_default_first() -> None:
    assert len(set(ACTIONS)) == 6
    assert ACTIONS[0] == NO_COMMITMENT
    assert {(c.reserve, c.preempt) for c in ACTIONS} == {
        (r, p) for r in (0, 1, 2) for p in (False, True)
    }


def test_features_do_not_depend_on_fleet_size_except_its_own_entry() -> None:
    small = commitment_features(context(1), drones=5)
    big = commitment_features(context(2), drones=10)
    assert small.shape == (len(FEATURES),)
    size = FEATURES.index("fleet_size")
    urgent = FEATURES.index("open_urgent")  # an absolute count on purpose
    same = [i for i in range(len(FEATURES)) if i not in (size, urgent)]
    assert np.allclose(small[same], big[same])
    assert big[size] == pytest.approx(2 * small[size])


# -- the exported actor ----------------------------------------------------------


def test_learned_policy_is_greedy_and_deterministic(tmp_path: Path) -> None:
    layers = random_layers()
    policy = LearnedCommitmentPolicy.load(10, save_weights(tmp_path / "w.npz", layers))
    ctx = context()
    x = commitment_features(ctx, 10).astype(np.float64)
    for i, (w, b) in enumerate(layers):
        x = w @ x + b
        x = np.tanh(x) if i < len(layers) - 1 else x
    assert policy.decide(ctx) == ACTIONS[int(np.argmax(x))]
    assert all(policy.decide(ctx) == policy.decide(ctx) for _ in range(5))


def test_weights_for_other_features_are_refused(tmp_path: Path) -> None:
    path = save_weights(tmp_path / "w.npz", random_layers(), features=FEATURES[:-1] + ("x",))
    with pytest.raises(ValueError, match="different features"):
        LearnedCommitmentPolicy.load(10, path)


def test_learned_policy_builds_from_the_registry_and_draws_no_randomness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "CAUSE_COMMITMENT_WEIGHTS", str(save_weights(tmp_path / "w.npz", random_layers(1)))
    )
    config = loaded()
    streams = []
    for name in ("none", "learned"):
        sim = Simulation(config, policy=build_policy("urgency", config),
                         commitment_policy=build_commitment_policy(name, config))
        sim.run(600)
        streams.append([(a.asset_id, a.tick, a.magnitude) for a in sim.state.anomalies])
    assert streams[0] == streams[1]


# -- the speed-ups -------------------------------------------------------------


def test_neighbour_memo_follows_every_grid_change() -> None:
    grid = Grid(SimConfig().grid)
    cell = (10, 10, 0)
    assert len(grid.neighbors(cell)) == 8
    grid.add_obstacle_rect(11, 10, 11, 10)  # no revision bump: cleared by hand
    assert (11, 10, 0) not in [n for n, _ in grid.neighbors(cell)]
    grid.add_no_fly_zone(
        NoFlyZone(id="z", polygon_cells=[(9, 10)], blocked_layers=[0], created_tick=0)
    )
    assert (9, 10, 0) not in [n for n, _ in grid.neighbors(cell)]
    grid.remove_no_fly_zone("z")
    assert (9, 10, 0) in [n for n, _ in grid.neighbors(cell)]


# -- the environment -------------------------------------------------------------


def test_env_with_energy_switch_acting_is_the_harness_run() -> None:
    pytest.importorskip("gymnasium")
    sys.path.insert(0, str(_REPO_ROOT / "experiments" / "rl"))
    from commitment_env import CommitmentEnv

    env = CommitmentEnv(scenario="anomaly_scarce", ticks=600)
    obs, _ = env.reset(options={"sim_seed": 4})
    assert obs.shape == (len(FEATURES),)
    switch = EnergySwitchPolicy()
    rewards = []
    while True:
        obs, reward, terminated, truncated, info = env.step(
            ACTIONS.index(switch.decide(env.last_ctx))
        )
        rewards.append(reward)
        assert not terminated
        if truncated:
            break
    assert len(rewards) == 24  # decisions at ticks 1, 26, ..., 576
    assert all(r <= 0 for r in rewards)

    sys.path.insert(0, str(_REPO_ROOT / "experiments"))
    from run_experiment import SCENARIOS, apply_overrides

    config = apply_overrides(SimConfig(seed=4), SCENARIOS["anomaly_scarce"])
    ref = Simulation(config, policy=build_policy("urgency", config),
                     commitment_policy=EnergySwitchPolicy())
    ref.run(600)
    assert env.sim is not None
    assert env.sim.metrics.rows == ref.metrics.rows
