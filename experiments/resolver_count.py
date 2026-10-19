"""How often greedy and optimal winner determination pick different matchings.

Explains Finding 34's null ("Mechanism"). Every auction round resolves the SAME
bids with both resolvers and records whether the matchings differ; the run's
own resolver still drives the simulation. Neither resolver draws from
state.rng, so measuring does not perturb the run: the perturbation check
compares each run's summary with the citable `optimal/` campaign.

Runs simulations (16 cells x seeds x 4000 ticks), unlike the other scripts here.

    python experiments/resolver_count.py --jobs 8 --seeds 10 \
        --reference data/runs/optimal --out data/runs/optimal/analysis
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "experiments"))

from cause.bidding import auction  # noqa: E402
from cause.config import SimConfig  # noqa: E402
from cause.metrics import MetricsLogger  # noqa: E402
from cause.sim import (  # noqa: E402
    Simulation,
    auction_of,
    build_commitment_policy,
    build_idle_policy,
    build_policy,
    split_policy_spec,
)
from run_experiment import SCENARIOS, apply_overrides  # noqa: E402

WORLDS = ["anomaly", "anomaly_spare", "anomaly_sparse", "anomaly_scarce"]
POLICIES = ["urgency", "urgency+optimal", "urgency+preempt", "urgency+preempt+optimal"]
TICKS = 4000


def pairs(awards: Any) -> set[tuple[str, str]]:
    return {(a.drone_id, a.task_id) for a in awards}


def one(job: tuple[str, str, int]) -> dict[str, Any]:
    world, policy, seed = job
    config = apply_overrides(SimConfig(seed=seed), SCENARIOS[world])
    config = apply_overrides(config, {"auction.resolver": auction_of(policy)})
    bid, idle, commit = split_policy_spec(policy)
    sim = Simulation(config, policy=build_policy(bid, config), metrics=MetricsLogger(),
                     idle_policy=build_idle_policy(idle, config),
                     commitment_policy=build_commitment_policy(commit, config))
    stats = Counter()
    sizes = Counter()  # (drones bidding, tasks bid on) per round, capped at 4
    live = sim.resolve

    def both(bids: Any) -> Any:
        bids = list(bids)
        g, o = auction.resolve(bids), auction.resolve_optimal(bids)
        feas = [b for b in bids if b.feasible]
        nd, nt = len({b.drone_id for b in feas}), len({b.task_id for b in feas})
        if feas:
            stats["rounds"] += 1
            sizes[(min(nd, 4), min(nt, 4))] += 1
            if nd >= 2 and nt >= 2:
                stats["contested"] += 1  # a matching choice exists at all
            if pairs(g) != pairs(o):
                stats["differ"] += 1
                stats["value_gap"] += sum(a.value for a in o) - sum(a.value for a in g)
                stats["award_gap"] += len(o) - len(g)
        return live(bids)

    sim.resolve = both
    sim.run(TICKS)
    s = sim.metrics.summarise(sim.state, config, policy)
    return {"world": world, "policy": policy, "seed": seed, **stats,
            "sizes": {f"{d}x{t}": n for (d, t), n in sizes.items()},
            "weighted_anomaly_response_ticks": s["weighted_anomaly_response_ticks"],
            "mean_latency_ticks": s["mean_latency_ticks"]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--seeds", type=int, default=10)
    parser.add_argument("--reference", type=Path, required=True,
                        help="the optimal campaign whose summaries the runs must equal")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    todo = [(w, p, s) for w in WORLDS for p in POLICIES for s in range(1, args.seeds + 1)]
    with ProcessPoolExecutor(args.jobs) as ex:
        rows = list(ex.map(one, todo))
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "resolver_count.json").write_text(json.dumps(rows, indent=1))

    lines: list[str] = []
    mismatch = 0
    for r in rows:
        run = args.reference / f"{r['world']}__{r['policy']}__s{r['seed']}"
        ref = json.loads((run / "summary.json").read_text())
        for k in ("weighted_anomaly_response_ticks", "mean_latency_ticks"):
            mismatch += ref[k] != r[k]
    lines.append(f"perturbation check: {mismatch} mismatches over {len(rows)} runs\n")

    lines.append(f"{'world':<15}{'policy':<26}{'rounds':>8}{'contested':>11}{'differ':>9}"
                 f"{'differ/contested':>18}{'value gap/diff':>16}{'award gap':>11}")
    for w in WORLDS:
        for p in POLICIES:
            rs = [r for r in rows if r["world"] == w and r["policy"] == p]
            t: Counter[str] = Counter()
            for r in rs:
                t.update({k: r.get(k, 0) for k in
                          ("rounds", "contested", "differ", "value_gap", "award_gap")})
            dc = t["differ"] / t["contested"] if t["contested"] else 0
            vg = t["value_gap"] / t["differ"] if t["differ"] else 0
            lines.append(
                f"{w:<15}{p:<26}{t['rounds']:>8}{t['contested'] / t['rounds']:>10.1%}"
                f"{t['differ'] / t['rounds']:>9.2%}{dc:>18.2%}{vg:>16.4f}{t['award_gap']:>11}"
            )

    sizes: Counter[str] = Counter()
    for r in rows:
        sizes.update(r["sizes"])
    total = sum(sizes.values())
    lines.append("\nround shape (drones x tasks with feasible bids, 4 = 4+):")
    for k, n in sorted(sizes.items(), key=lambda kv: -kv[1])[:10]:
        lines.append(f"  {k:<6}{n / total:>7.1%}")
    text = "\n".join(lines)
    (args.out / "resolver_count.txt").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
