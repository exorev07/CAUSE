"""CBBA bundles: score the pre-registered hypotheses H1-H4 (ADR 0017 §8, Finding 40).

Reads a campaign built from `configs/cbba.yaml`, and the L sweep from
`configs/cbba_sweep.yaml` if given. Each `+cbba` / `+cbba_firm` arm is paired
with the greedy arm of the same world by (policy, seed); tests are one-sided
Wilcoxon signed-rank on the paired runs. ASCII output only.

    python experiments/cbba.py --runs data/runs/cbba --sweep data/runs/cbba_sweep
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from scipy.stats import wilcoxon

ROOT = Path(__file__).resolve().parents[1]
parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--runs", type=Path, required=True)
parser.add_argument("--sweep", type=Path)
args = parser.parse_args()

WORLDS = ["nominal", "energy_scarce", "anomaly_scarce", "anomaly"]
POLICIES = ["nearest", "urgency+preempt"]
ARMS = ["", "+cbba", "+cbba_firm"]
# Where each greedy arm was recorded before, for the bit-identity check.
REFERENCES = {
    ("nominal", "nearest"): "baselines_v4",
    ("energy_scarce", "nearest"): "baselines_v4",
    ("anomaly", "nearest"): "baselines_v4",
    ("anomaly_scarce", "nearest"): "commitment_v2",
    ("anomaly", "urgency+preempt"): "commitment_v2",
    ("anomaly_scarce", "urgency+preempt"): "commitment_v2",
}
SAME = ["tasks_completed", "mean_latency_ticks", "total_energy",
        "weighted_anomaly_response_ticks", "drones_grounded"]


def load(path: Path) -> dict[tuple[str, str], dict[int, dict]]:
    rows: dict[tuple[str, str], dict[int, dict]] = defaultdict(dict)
    for f in path.glob("*/summary.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        rows[(s["scenario"], s["policy"])][s["seed"]] = s
    return rows


rows = load(args.runs)


def paired(world: str, a: str, b: str, key: str) -> tuple[list[float], list[float]]:
    ra, rb = rows[(world, a)], rows[(world, b)]
    seeds = sorted(set(ra) & set(rb))
    return [float(ra[s][key] or 0) for s in seeds], [float(rb[s][key] or 0) for s in seeds]


def change(base: list[float], arm: list[float]) -> float:
    return mean(arm) / mean(base) - 1 if mean(base) else float("nan")


def p_less(base: list[float], arm: list[float]) -> float:
    """One-sided: arm < base."""
    if all(x == y for x, y in zip(base, arm, strict=True)):
        return 1.0
    return float(wilcoxon(base, arm, alternative="greater").pvalue)


def verdict(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


out: list[str] = []

# -- greedy arms reproduce their references ----------------------------------
bad = []
for (world, policy), camp in REFERENCES.items():
    for seed, s in rows[(world, policy)].items():
        ref = ROOT / "data/runs" / camp / f"{world}__{policy}__s{seed}" / "summary.json"
        if not ref.exists():
            continue
        r = json.loads(ref.read_text(encoding="utf-8"))
        diff = {k: (s.get(k), r.get(k)) for k in SAME if s.get(k) != r.get(k)}
        if diff:
            bad.append((world, policy, seed, diff))
out.append(f"greedy arms reproduce references: {'yes' if not bad else bad[:5]}")

# -- the table -----------------------------------------------------------------
out.append("\nworld | policy | n | latency | completion | dist | energy | w.anomaly resp | "
           "grounded | appends | promotions | preemptions")
for world in WORLDS:
    for policy in POLICIES:
        for arm in ARMS:
            rs = list(rows[(world, policy + arm)].values())
            if not rs:
                continue

            def m(key: str, rs: list[dict] = rs) -> float:
                vals = [r[key] for r in rs if r.get(key) is not None]
                return mean(vals) if vals else float("nan")

            out.append(
                f"{world} | {policy + arm} | {len(rs)} | {m('mean_latency_ticks'):.1f} | "
                f"{m('completion_rate'):.3f} | {m('total_distance'):.0f} | "
                f"{m('total_energy'):.0f} | {m('weighted_anomaly_response_ticks'):.1f} | "
                f"{sum(r['drones_grounded'] for r in rs)} | {m('bundle_appends'):.0f} | "
                f"{m('bundle_promotions'):.0f} | {m('preemptions'):.1f}"
            )

# -- relative change vs greedy, with p --------------------------------------
out.append("\nchange vs greedy (p = one-sided Wilcoxon that the arm is lower)")
for world in WORLDS:
    for policy in POLICIES:
        for arm in ARMS[1:]:
            parts = []
            for label, key in (("latency", "mean_latency_ticks"),
                               ("wresp", "weighted_anomaly_response_ticks"),
                               ("distance", "total_distance"),
                               ("energy", "total_energy")):
                a, b = paired(world, policy, policy + arm, key)
                if not a or not any(a):
                    continue
                parts.append(f"{label} {change(a, b):+.1%} (p={p_less(a, b):.3f})")
            out.append(f"{world} | {policy + arm} | " + " | ".join(parts))

# -- H1-H4 ---------------------------------------------------------------------
out.append("\n=== pre-registered ===")
a, b = paired("nominal", "nearest", "nearest+cbba", "mean_latency_ticks")
c, p = change(a, b), p_less(a, b)
out.append(f"H1 nominal nearest+cbba latency {c:+.1%}, p = {p:.4f}  [<= -5%, p < 0.05] "
           f"{verdict(c <= -0.05 and p < 0.05)}")

for policy in POLICIES:
    a, b = paired("anomaly", policy, policy + "+cbba", "mean_latency_ticks")
    c = change(a, b)
    out.append(f"H2 anomaly {policy}+cbba latency {c:+.1%}  [|change| < 3%] "
               f"{verdict(abs(c) < 0.03)}")

for world in WORLDS:
    for policy in POLICIES:
        arm = policy + "+cbba"
        a, b = paired(world, policy, arm, "completion_rate")
        drop = mean(a) - mean(b)
        g0, g1 = paired(world, policy, arm, "drones_grounded")
        ok = drop <= 0.01 and sum(g1) <= sum(g0)
        line = (f"H3 {world} {arm}: completion {-drop:+.3f}, grounded {sum(g0):.0f} -> "
                f"{sum(g1):.0f}")
        if world in ("anomaly", "anomaly_scarce"):
            w0, w1 = paired(world, policy, arm, "weighted_anomaly_response_ticks")
            cw = change(w0, w1)
            ok = ok and cw <= 0.05
            line += f", w.anomaly resp {cw:+.1%}"
        out.append(f"{line}  [completion >= -1 pt, grounded not up, resp <= +5%] {verdict(ok)}")

a, b = paired("anomaly_scarce", "urgency+preempt+cbba_firm", "urgency+preempt+cbba",
              "weighted_anomaly_response_ticks")
c, p = change(b, a), p_less(a, b)  # firm vs replan; p that replan is lower than firm
out.append(f"H4 anomaly_scarce urgency+preempt: firm vs replan w.anomaly resp {c:+.1%}, "
           f"p = {p:.4f}  [firm worse, p < 0.05] {verdict(c > 0 and p < 0.05)}")

# -- L sweep ---------------------------------------------------------------------
if args.sweep is not None:
    sweep = load(args.sweep)
    base = rows[("nominal", "nearest")]
    out.append("\nL sweep, nominal, nearest+cbba (latency vs greedy, distance)")
    for name, runs in [("L2", sweep[("nominal_L2", "nearest+cbba")]),
                       ("L3", rows[("nominal", "nearest+cbba")]),
                       ("L5", sweep[("nominal_L5", "nearest+cbba")])]:
        seeds = sorted(set(base) & set(runs))
        if not seeds:
            continue
        g = [base[s]["mean_latency_ticks"] for s in seeds]
        r = [runs[s]["mean_latency_ticks"] for s in seeds]
        d = mean(runs[s]["total_distance"] for s in seeds)
        out.append(f"{name}: latency {mean(r):.1f} ({change(g, r):+.1%}), distance {d:.0f}")

text = "\n".join(out)
target = args.runs / "analysis"
target.mkdir(exist_ok=True)
(target / "hypotheses.txt").write_text(text, encoding="utf-8")
print(text.encode("ascii", "replace").decode())
