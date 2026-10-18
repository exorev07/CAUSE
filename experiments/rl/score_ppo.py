"""Score the PPO campaign exactly as pre-registered (docs/paper/notes.md, 2026-10-18).

    python experiments/rl/score_ppo.py --runs data/runs/ppo_commitment

Primary: the composite (mean of the % change in weighted anomaly response and
in mean latency), `urgency+learned` vs `urgency+energy_switch`, paired by seed
over the four named scenarios. Secondary: per scenario and metric, also against
`preempt` and the best fixed setting. Held-out worlds are reported separately.
Sanity: how often the learned policy turns preemption on under load.

Writes `<runs>/analysis/ppo_score.md` and prints the same.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
from scipy import stats

_HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(_HERE), str(_HERE.parents[1] / "backend"), str(_HERE.parent)]

NAMED = ["anomaly", "anomaly_spare", "anomaly_sparse", "anomaly_scarce"]
LEARNED = "urgency+learned"
SWITCH = "urgency+energy_switch"
PREEMPT = "urgency+preempt"
RESERVE = "urgency+preempt_reserve"
METRICS = {"weighted_anomaly_response_ticks": "anomaly", "mean_latency_ticks": "latency"}


def load(runs: Path) -> dict[tuple[str, str, int], dict]:
    out = {}
    for path in runs.glob("*/summary.json"):
        s = json.loads(path.read_text(encoding="utf-8"))
        out[(s["scenario"], s["policy"], int(s["seed"]))] = s
    return out


def pct(a: float, b: float) -> float:
    return 100.0 * (a - b) / b


def deltas(data, scenario: str, policy: str, ref: str) -> dict[str, np.ndarray]:
    """Per-seed % changes of `policy` vs `ref`, per metric and composite."""
    seeds = sorted(
        s for (sc, p, s) in data if sc == scenario and p == policy and (sc, ref, s) in data
    )
    out: dict[str, list[float]] = {name: [] for name in METRICS.values()}
    out["composite"], out["completion_pts"] = [], []
    for seed in seeds:
        a, b = data[(scenario, policy, seed)], data[(scenario, ref, seed)]
        parts = []
        for key, name in METRICS.items():
            d = pct(a[key], b[key])
            out[name].append(d)
            parts.append(d)
        out["composite"].append(float(np.mean(parts)))
        out["completion_pts"].append(100.0 * (a["completion_rate"] - b["completion_rate"]))
    return {k: np.array(v) for k, v in out.items()}


def test(x: np.ndarray) -> str:
    if len(x) < 2:
        return "n/a"
    t = stats.ttest_1samp(x, 0.0)
    w = stats.wilcoxon(x) if np.any(x != 0) else None
    star = "*" if t.pvalue < 0.05 else ""
    wp = f", Wilcoxon p={w.pvalue:.3f}" if w is not None else ""
    return f"{x.mean():+.2f}%{star} (t p={t.pvalue:.3f}{wp}, n={len(x)})"


def verdict(x: np.ndarray) -> str:
    p = stats.ttest_1samp(x, 0.0).pvalue
    if p >= 0.05:
        return "MATCHES energy_switch (no significant difference)"
    return "BEATS energy_switch" if x.mean() < 0 else "LOSES to energy_switch"


def best_fixed(data, scenario: str) -> str:
    """The oracle choice between preempt and preempt_reserve, on these seeds."""
    def mean_cost(p: str) -> float:
        d = deltas(data, scenario, p, SWITCH)["composite"]
        return float(d.mean()) if len(d) else float("inf")
    return min((PREEMPT, RESERVE), key=mean_cost)


def sanity(seeds: int) -> dict[str, float]:
    """Share of decisions with preemption on, learned policy, under load."""
    from cause.bidding.commitment import ACTIONS, LearnedCommitmentPolicy
    from commitment_env import CommitmentEnv

    shares = {}
    for scenario in ("anomaly", "anomaly_sparse"):
        on = total = 0
        for seed in range(1, seeds + 1):
            env = CommitmentEnv(scenario=scenario)
            env.reset(options={"sim_seed": seed})
            policy = LearnedCommitmentPolicy.load(env.sim.config.drones.count)
            while True:
                c = policy.decide(env.last_ctx)
                on, total = on + c.preempt, total + 1
                *_, trunc, _ = env.step(ACTIONS.index(c))
                if trunc:
                    break
        shares[scenario] = on / total
    return shares


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=Path, default=Path("data/runs/ppo_commitment"))
    parser.add_argument("--sanity-seeds", type=int, default=3)
    args = parser.parse_args()
    data = load(args.runs)
    scenarios = sorted({sc for (sc, _, _) in data})
    lines: list[str] = []
    say = lines.append

    say("# PPO bounded check: pre-registered scoring\n")
    pooled = np.concatenate([deltas(data, s, LEARNED, SWITCH)["composite"] for s in NAMED])
    say("## Primary: learned vs energy_switch, composite, four named scenarios\n")
    say(f"- {test(pooled)}")
    say(f"- **{verdict(pooled)}**\n")

    for title, group in (("Named scenarios", NAMED),
                         ("Held out (never pooled)", [s for s in scenarios if s not in NAMED])):
        say(f"## Secondary: {title}\n")
        say("| Scenario | vs | anomaly | latency | composite | completion (pts) |")
        say("|---|---|---|---|---|---|")
        for s in group:
            fixed = best_fixed(data, s)
            for ref in dict.fromkeys((SWITCH, PREEMPT, fixed)):  # best fixed may be preempt
                d = deltas(data, s, LEARNED, ref)
                if not len(d["composite"]):
                    continue
                label = ref.removeprefix("urgency+") + (" (best fixed)" if ref == fixed else "")
                say(f"| {s} | {label} | {test(d['anomaly'])} | {test(d['latency'])} | "
                    f"{test(d['composite'])} | {d['completion_pts'].mean():+.2f} |")
        say("")

    say("## Ceiling: best fixed vs energy_switch, composite\n")
    for s in NAMED:
        fixed = best_fixed(data, s)
        d = deltas(data, s, fixed, SWITCH)["composite"]
        say(f"- {s}: {fixed.removeprefix('urgency+')} {test(d)}")
    say("")

    shares = sanity(args.sanity_seeds)
    say(f"## Sanity: preempt on under load ({args.sanity_seeds} seeds; bar ≥ 90%)\n")
    for s, share in shares.items():
        say(f"- {s}: {100 * share:.1f}% {'pass' if share >= 0.9 else '**FAIL**'}")

    text = "\n".join(lines)
    out = args.runs / "analysis" / "ppo_score.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text + "\n", encoding="utf-8")
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))


if __name__ == "__main__":
    main()
