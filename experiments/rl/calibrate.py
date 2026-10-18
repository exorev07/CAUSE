"""Calibrate and gate the commitment environment before any training.

Three checks, all through `CommitmentEnv` with hand policies acting:

1. **Fidelity:** `energy_switch` acting through the env reproduces the
   harness's own run (`run_experiment.execute`) exactly. If not, the agent
   trains in a different world from the one it is evaluated in.
2. **Scale:** the raw size of each cost term per regime, which sets A_REF and
   R_REF (anomaly criticality per unit anomaly rate; live tasks per asset).
3. **Alignment:** per named scenario, the mean episode reward of each fixed
   setting next to the two paper metrics. The reward has to rank them the way
   the metrics do, or PPO optimises the wrong thing.

    python experiments/rl/calibrate.py --seeds 3 --jobs 4
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parents[1] / "backend"), str(_HERE.parent)]

from cause.bidding.commitment import CommitmentPolicy  # noqa: E402
from cause.sim import COMMITMENT_POLICIES  # noqa: E402
from commitment_env import ACTIONS, CommitmentEnv, sample_regime  # noqa: E402

NAMED = ["anomaly", "anomaly_spare", "anomaly_sparse", "anomaly_scarce"]
KEYS = ("weighted_anomaly_response_ticks", "mean_latency_ticks", "completion_rate")


class _Fixed:
    def __init__(self, index: int) -> None:
        self.index = index
        c = ACTIONS[index]
        self.name = f"r{c.reserve}{'p' if c.preempt else ''}"


def _policy(name: str) -> CommitmentPolicy | _Fixed:
    if name.startswith("a"):
        return _Fixed(int(name[1:]))
    return COMMITMENT_POLICIES[name]()


def episode(job: tuple[str, str | None, dict[str, Any] | None, int]) -> dict[str, Any]:
    policy_name, scenario, overrides, seed = job
    env = CommitmentEnv(scenario=scenario, overrides=overrides)
    policy = _policy(policy_name)
    obs, _ = env.reset(seed=seed, options={"sim_seed": seed})
    total, steps = 0.0, 0
    raw_a, raw_r = [], []
    while True:
        if isinstance(policy, _Fixed):
            action = policy.index
        else:
            action = ACTIONS.index(policy.decide(env.last_ctx))
        obs, reward, term, trunc, info = env.step(action)
        total += reward
        steps += 1
        raw_a.append(env.last_raw[0])
        raw_r.append(env.last_raw[1])
        if term or trunc:
            break
    summary = info["summary"]
    cfg = env.sim.config
    return {
        "policy": policy_name,
        "scenario": scenario or "random",
        "seed": seed,
        "regime": env.regime,
        "return": total,
        "mean_reward": total / steps,
        # Raw term sizes, normalised only by the regime scale, for A_REF/R_REF.
        "a_per_rate": float(np.mean(raw_a)) / cfg.anomalies.rate,
        "r_per_asset": float(np.mean(raw_r)) / cfg.assets.count,
        **{k: summary[k] for k in KEYS},
        "summary": summary,
    }


def fidelity(seed: int) -> list[str]:
    """energy_switch through the env vs the harness, metric by metric."""
    from run_experiment import RunSpec, execute

    with tempfile.TemporaryDirectory() as tmp:
        spec = RunSpec(
            policy="urgency+energy_switch", scenario="anomaly_scarce", seed=seed,
            ticks=4000, out_root=Path(tmp),
        )
        ref = execute(spec)
    got = episode(("energy_switch", "anomaly_scarce", None, seed))["summary"]
    skip = {"run_id", "policy", "wall_seconds", "scenario"}
    return [k for k in ref if k not in skip and ref[k] != got.get(k)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--random", type=int, default=12, help="random regimes for scale")
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("data/rl/calibration.json"))
    args = parser.parse_args()

    print("fidelity mismatches:", fidelity(seed=3) or "none", flush=True)

    policies = ["energy_switch"] + [f"a{i}" for i in range(len(ACTIONS))]
    jobs: list[tuple[str, str | None, dict[str, Any] | None, int]] = [
        (p, s, None, seed) for s in NAMED for p in policies for seed in range(1, args.seeds + 1)
    ]
    rng = np.random.default_rng(2026)
    for i in range(args.random):
        regime = sample_regime(rng).overrides()
        jobs.append(("energy_switch", None, regime, 500 + i))

    with ProcessPoolExecutor(args.jobs) as pool:
        rows = list(pool.map(episode, jobs))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps([{k: v for k, v in r.items() if k != "summary"} for r in rows], indent=1),
        encoding="utf-8",
    )

    es = [r for r in rows if r["policy"] == "energy_switch"]
    print(f"\nscale over {len(es)} energy_switch episodes:")
    print(f"  a_per_rate  mean {np.mean([r['a_per_rate'] for r in es]):.2f}"
          f"  range {min(r['a_per_rate'] for r in es):.2f}-{max(r['a_per_rate'] for r in es):.2f}")
    print(f"  r_per_asset mean {np.mean([r['r_per_asset'] for r in es]):.3f}"
          f"  range {min(r['r_per_asset'] for r in es):.3f}-"
          f"{max(r['r_per_asset'] for r in es):.3f}")

    print("\nalignment (mean over seeds): reward | weighted anomaly | latency | completion")
    for s in NAMED:
        print(f"  {s}")
        for p in policies:
            sel = [r for r in rows if r["scenario"] == s and r["policy"] == p]
            name = p if p == "energy_switch" else _Fixed(int(p[1:])).name
            print(f"    {name:14s} {np.mean([r['mean_reward'] for r in sel]):8.4f}"
                  f" | {np.mean([r[KEYS[0]] for r in sel]):6.1f}"
                  f" | {np.mean([r[KEYS[1]] for r in sel]):6.1f}"
                  f" | {np.mean([r[KEYS[2]] for r in sel]):.3f}")


if __name__ == "__main__":
    main()
