"""Gym environment over the `CommitmentPolicy` seam (ADR 0015).

One step is one fleet-level commitment decision: every `decision_every` (25)
ticks the simulation stops at step 2b, the agent sees the `CommitmentContext`
as features and picks one of six settings (reserve 0/1/2 x preempt off/on),
and the world runs until the next decision. An episode is one 4000-tick run,
the same length every campaign uses.

Each episode samples a fresh world (load, fleet size, energy, anomaly rate) so
the policy has to infer the regime from what it sees (ADR 0011). Training seeds
are drawn from 100_000 up; every campaign uses seeds below 100, so no training
episode reproduces an evaluation world.

**Reward.** Both paper metrics are means over events, and both have an exact
per-tick form (Little's law), which is what makes them dense:

- sum over anomalies of criticality x response time = the integral over time
  of the summed criticality of anomalies still open (on taskable assets only:
  the rest are never answered by any policy, see `_finish`);
- sum of task latencies = the integral of the number of live tasks.

So each tick costs `open_anomaly_criticality / A_REF + live_tasks / R_REF`, and
a step's reward is minus the mean cost over its ticks. Each term is divided by
its typical size under `energy_switch` (measured, see `calibrate.py`), and the
references scale with the anomaly rate and the asset count, so in every regime
a 1% change in weighted anomaly response is worth about as much as a 1% change
in routine latency. That weight is the one ADR 0015 says the paper must state.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import gymnasium as gym
import numpy as np

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "backend"))
sys.path.insert(0, str(_REPO_ROOT / "experiments"))

from cause.bidding.commitment import (  # noqa: E402
    ACTIONS,
    FEATURES,
    Commitment,
    CommitmentContext,
    commitment_features,
)
from cause.config import SimConfig  # noqa: E402
from cause.metrics import MetricsLogger  # noqa: E402
from cause.sim import Simulation, build_policy  # noqa: E402
from cause.types import TaskStatus  # noqa: E402
from run_experiment import SCENARIOS, apply_overrides  # noqa: E402

EPISODE_TICKS = 4000
TRAIN_SEED_BASE = 100_000

# Typical size of each cost term under energy_switch, after dividing by the
# anomaly rate and the asset count respectively. Set by calibrate.py.
A_REF = 27.4
R_REF = 0.156

_LIVE = (TaskStatus.OPEN, TaskStatus.ASSIGNED, TaskStatus.IN_PROGRESS)


@dataclass(frozen=True)
class Regime:
    """One training world. Each field is a SimConfig override."""

    assets: int
    rate_max: float
    drones: int
    drain_move: float
    charge_rate: float
    anomaly_rate: float

    def overrides(self) -> dict[str, Any]:
        return {
            "assets.count": self.assets,
            "assets.uncertainty_rate_max": self.rate_max,
            "drones.count": self.drones,
            "drones.drain_move": self.drain_move,
            "drones.charge_rate": self.charge_rate,
            "anomalies.rate": self.anomaly_rate,
        }


def sample_regime(rng: np.random.Generator) -> Regime:
    """A world from the box spanned by the four named anomaly scenarios.

    `anomaly` (110 assets, fast decay), `anomaly_sparse` (5 drones),
    `anomaly_scarce` (drain 0.08, charge 0.3) and `anomaly_spare` (the defaults)
    are all corners or interior points, plus anomaly rates from half to double.
    Energy is one scarcity knob, because drain and charge move together in
    every energy scenario the project has.
    """
    scarcity = float(rng.uniform(0.0, 1.0))
    return Regime(
        assets=int(rng.integers(50, 121)),
        rate_max=float(rng.uniform(0.0022, 0.0040)),
        drones=int(rng.integers(5, 16)),
        drain_move=0.012 + scarcity * (0.08 - 0.012),
        charge_rate=0.9 - scarcity * (0.9 - 0.3),
        anomaly_rate=float(rng.uniform(0.005, 0.02)),
    )


class CommitmentEnv(gym.Env):
    """Six commitment settings, chosen every 25 ticks, in a random world."""

    metadata: dict[str, Any] = {"render_modes": []}

    def __init__(
        self,
        scenario: str | None = None,
        overrides: dict[str, Any] | None = None,
        ticks: int = EPISODE_TICKS,
    ) -> None:
        """Random worlds by default; `scenario` or `overrides` pins one."""
        self.fixed = overrides if overrides is not None else (
            SCENARIOS[scenario] if scenario is not None else None
        )
        self.ticks = ticks
        self.action_space = gym.spaces.Discrete(len(ACTIONS))
        self.observation_space = gym.spaces.Box(
            low=-1.0, high=10.0, shape=(len(FEATURES),), dtype=np.float32
        )
        self.sim: Simulation | None = None
        self.regime: dict[str, Any] = {}

    # -- gym API ------------------------------------------------------------

    def reset(
        self, *, seed: int | None = None, options: dict[str, Any] | None = None
    ) -> tuple[np.ndarray, dict[str, Any]]:
        super().reset(seed=seed)
        options = options or {}
        sim_seed = options.get("sim_seed")
        if sim_seed is None:
            sim_seed = int(self.np_random.integers(TRAIN_SEED_BASE, 2**31 - 1))
        if self.fixed is not None:
            overrides = dict(self.fixed)
        else:
            overrides = sample_regime(self.np_random).overrides()
        config = apply_overrides(SimConfig(seed=sim_seed), overrides)
        self.regime = {**overrides, "seed": sim_seed}

        self.sim = Simulation(
            config, policy=build_policy("urgency", config), metrics=MetricsLogger()
        )
        self._threshold = config.tasks.generation_threshold
        self._a_ref = A_REF * config.anomalies.rate if config.anomalies.rate > 0 else 1.0
        self._r_ref = R_REF * config.assets.count
        self._live: set[str] = set()
        self._seen_seq = 0
        self._open_anoms: list[int] = []
        self._seen_anoms = 0
        self._actions: list[int] = []
        self.last_raw = (0.0, 0.0)

        ctx = self._advance()
        assert ctx is not None, "an episode must contain at least one decision"
        return self._obs(ctx), {"regime": self.regime}

    def step(self, action: int) -> tuple[np.ndarray, float, bool, bool, dict[str, Any]]:
        sim = self.sim
        assert sim is not None
        self._actions.append(int(action))
        sim.commitment = ACTIONS[int(action)]
        crit, live = self._finish()
        n = 1
        ctx = None
        while sim.state.tick < self.ticks:
            sim.begin_tick()
            ctx = sim.commitment_context()
            if ctx is not None:
                break
            c, v = self._finish()
            crit, live, n = crit + c, live + v, n + 1
        # Raw term sizes over the step, kept for calibration and diagnostics.
        self.last_raw = (crit / n, live / n)
        reward = -(crit / self._a_ref + live / self._r_ref) / n
        if ctx is None:
            # The run is over; the next decision never comes. Truncated, not
            # terminated: the world would have gone on, so PPO bootstraps.
            info = {"regime": self.regime, "summary": self.summary(), "actions": self._actions}
            return np.zeros(len(FEATURES), dtype=np.float32), reward, False, True, info
        return self._obs(ctx), reward, False, False, {}

    # -- internals ------------------------------------------------------------

    def _advance(self) -> CommitmentContext | None:
        """Run whole ticks until one stops at a decision; None at the end."""
        sim = self.sim
        assert sim is not None
        while sim.state.tick < self.ticks:
            sim.begin_tick()
            ctx = sim.commitment_context()
            if ctx is not None:
                return ctx
            sim.finish_tick()
        return None

    def _finish(self) -> tuple[float, int]:
        """Complete the paused tick; return open-anomaly criticality and live tasks."""
        sim = self.sim
        assert sim is not None
        sim.finish_tick()
        state = sim.state

        # Live tasks, maintained incrementally: the task table keeps every task
        # ever made, and scanning it each tick would cost more than the tick.
        while self._seen_seq < state.next_task_seq:
            self._live.add(f"task-{self._seen_seq:05d}")
            self._seen_seq += 1
        self._live = {
            t for t in self._live if t in state.tasks and state.tasks[t].status in _LIVE
        }
        while self._seen_anoms < len(state.anomalies):
            record = state.anomalies[self._seen_anoms]
            # An anomaly on an asset that can never be tasked (criticality below
            # the generation threshold, Finding 27) is open for the rest of the
            # run under every policy. Counting it adds a constant that was ~80% of
            # this term and drowned the signal; the paper metric, a mean over
            # answered anomalies, excludes these too.
            if record.criticality >= self._threshold:
                self._open_anoms.append(self._seen_anoms)
            self._seen_anoms += 1
        self._open_anoms = [
            i for i in self._open_anoms if state.anomalies[i].resolved_tick is None
        ]
        crit = sum(state.anomalies[i].criticality for i in self._open_anoms)
        return crit, len(self._live)

    def _obs(self, ctx: CommitmentContext) -> np.ndarray:
        assert self.sim is not None
        self.last_ctx = ctx  # what a hand policy acting through the env decides on
        return commitment_features(ctx, self.sim.config.drones.count)

    def summary(self) -> dict[str, Any]:
        assert self.sim is not None
        return self.sim.metrics.summarise(self.sim.state, self.sim.config, "env")


def fixed_action(commitment: Commitment) -> int:
    return ACTIONS.index(commitment)
