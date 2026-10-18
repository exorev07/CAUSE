"""Train the PPO commitment policy (ADR 0015) and export it for the simulation.

    python experiments/rl/train_ppo.py --name run1 --steps 1000000 --envs 4

Writes `data/rl/<name>/`: checkpoints, tensorboard logs, `episodes.jsonl` (one
line per training episode: its world, its metrics, how often each setting was
chosen) and, at the end, `model.zip` plus `commitment_ppo.npz`, the numpy actor
`LearnedCommitmentPolicy` loads. Copy that file to
`experiments/rl/commitment_ppo.npz` to make it the policy campaigns evaluate.

Every hyperparameter is on the command line and recorded in `args.json`, so
the paper can state exactly how much tuning the learned policy got.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
from stable_baselines3 import PPO
from stable_baselines3.common.callbacks import BaseCallback, CheckpointCallback
from stable_baselines3.common.monitor import Monitor
from stable_baselines3.common.vec_env import SubprocVecEnv

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parents[1] / "backend"), str(_HERE.parent)]

from commitment_env import ACTIONS, CommitmentEnv  # noqa: E402
from export import export  # noqa: E402

SUMMARY_KEYS = (
    "weighted_anomaly_response_ticks",
    "mean_latency_ticks",
    "completion_rate",
    "preemptions",
)


def make_env(rank: int):
    def _init() -> Monitor:
        return Monitor(CommitmentEnv())

    return _init


class EpisodeLog(BaseCallback):
    """One JSON line per finished training episode."""

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path
        self.started = time.time()

    def _on_step(self) -> bool:
        for info in self.locals["infos"]:
            if "summary" not in info:
                continue
            counts = np.bincount(info["actions"], minlength=len(ACTIONS))
            row: dict[str, Any] = {
                "timesteps": self.num_timesteps,
                "minutes": round((time.time() - self.started) / 60, 2),
                "return": info["episode"]["r"],
                "regime": info["regime"],
                **{k: info["summary"].get(k) for k in SUMMARY_KEYS},
                "action_share": (counts / counts.sum()).round(3).tolist(),
            }
            with self.path.open("a", encoding="utf-8") as f:
                f.write(json.dumps(row) + "\n")
        return True


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True)
    parser.add_argument("--steps", type=int, default=1_000_000)
    parser.add_argument("--envs", type=int, default=4)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--lr", type=float, default=3e-4)
    # Two 160-decision episodes per env per rollout.
    parser.add_argument("--n-steps", type=int, default=320)
    parser.add_argument("--batch", type=int, default=320)
    parser.add_argument("--epochs", type=int, default=10)
    # A decision is 25 ticks; 0.95 discounts over ~20 decisions (~500 ticks),
    # the span of the recharge window the reserve acts through.
    parser.add_argument("--gamma", type=float, default=0.95)
    parser.add_argument("--gae-lambda", type=float, default=0.9)
    parser.add_argument("--ent", type=float, default=0.01)
    parser.add_argument("--clip", type=float, default=0.2)
    parser.add_argument("--checkpoint-every", type=int, default=100_000)
    args = parser.parse_args()

    out = Path("data/rl") / args.name
    out.mkdir(parents=True, exist_ok=True)
    (out / "args.json").write_text(json.dumps(vars(args), indent=2), encoding="utf-8")
    torch.set_num_threads(1)

    env = SubprocVecEnv([make_env(i) for i in range(args.envs)])
    env.seed(args.seed)
    model = PPO(
        "MlpPolicy",
        env,
        learning_rate=args.lr,
        n_steps=args.n_steps,
        batch_size=args.batch,
        n_epochs=args.epochs,
        gamma=args.gamma,
        gae_lambda=args.gae_lambda,
        ent_coef=args.ent,
        clip_range=args.clip,
        policy_kwargs={"net_arch": {"pi": [64, 64], "vf": [64, 64]}},
        tensorboard_log=str(out / "tb"),
        seed=args.seed,
        device="cpu",
        verbose=1,
    )
    checkpoints = CheckpointCallback(
        save_freq=max(args.checkpoint_every // args.envs, 1),
        save_path=str(out / "checkpoints"),
        name_prefix="ppo",
    )
    model.learn(
        total_timesteps=args.steps,
        callback=[checkpoints, EpisodeLog(out / "episodes.jsonl")],
        tb_log_name="ppo",
    )
    model.save(out / "model.zip")
    export(out / "model.zip", out / "commitment_ppo.npz")
    env.close()


if __name__ == "__main__":
    main()
