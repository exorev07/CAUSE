"""Export a trained PPO actor to the numpy file `LearnedCommitmentPolicy` loads.

    python experiments/rl/export.py data/rl/run1/model.zip experiments/rl/commitment_ppo.npz

Only the actor is kept (policy MLP + action head); the value function is a
training aid. The export is checked against SB3's own greedy prediction on
random observations, so a layer-order or activation mistake fails loudly here
rather than silently in a campaign.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE.parents[1] / "backend")]

from cause.bidding.commitment import FEATURES  # noqa: E402


def export(model_path: Path, out_path: Path) -> None:
    import torch
    from stable_baselines3 import PPO

    model = PPO.load(model_path, device="cpu")
    policy = model.policy
    linears = [m for m in policy.mlp_extractor.policy_net if isinstance(m, torch.nn.Linear)]
    if any(
        not isinstance(m, (torch.nn.Linear, torch.nn.Tanh))
        for m in policy.mlp_extractor.policy_net
    ):
        raise ValueError("export assumes SB3's default Linear/Tanh policy net")
    linears.append(policy.action_net)
    arrays: dict[str, np.ndarray] = {
        "features": np.array(FEATURES),
        "layers": np.array(len(linears)),
    }
    for i, layer in enumerate(linears):
        arrays[f"w{i}"] = layer.weight.detach().numpy().astype(np.float64)
        arrays[f"b{i}"] = layer.bias.detach().numpy().astype(np.float64)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(out_path, **arrays)

    # Same greedy action as SB3 on a spread of observations.
    rng = np.random.default_rng(0)
    obs = rng.uniform(0.0, 1.5, size=(2000, len(FEATURES))).astype(np.float32)
    want, _ = model.predict(obs, deterministic=True)
    x = obs.astype(np.float64).T
    for i in range(len(linears)):
        x = arrays[f"w{i}"] @ x + arrays[f"b{i}"][:, None]
        if i < len(linears) - 1:
            x = np.tanh(x)
    got = x.argmax(axis=0)
    mismatch = int((got != want).sum())
    if mismatch:
        raise AssertionError(f"numpy actor disagrees with SB3 on {mismatch}/2000 observations")
    print(f"exported {model_path} -> {out_path} (actor matches SB3 on 2000 observations)")


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
