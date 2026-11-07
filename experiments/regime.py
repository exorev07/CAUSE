"""Roadmap item 19 readout: does the firm fleet's queueing delay predict the regime map?

Tests H11a-H11e exactly as pre-registered in ADR 0021 §3 and
`configs/regime_map.yaml` (2026-11-07, before the runs):

- H11a  set A: g < 0 exactly where W/S > 1 at every significant point; <= 1 miss.
- H11b  set A: Spearman(W/S, g) <= -0.8.
- H11c  set B (held-out existing points): the same threshold, <= 1 miss.
- H11d  set A: `preempt_reauction` beats `reauction` (significant) wherever W/S > 1,
        and is within 2% (mean) wherever W/S < 0.5.
- H11e  set A: no drone grounded; every policy's drone-state shares within 5 points of
        firm's, else the point is flagged.

g is ADR 0019's composite of `urgency+preempt` vs `urgency+reauction` (`prior.composite`).
W/S is read from the firm `urgency` runs only: mean `wait_ticks` over mean
`service_ticks` of completed tasks, each averaged over seeds before the ratio.

    python experiments/regime.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd
from scipy import stats

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print, _save, _style  # noqa: E402
from prior import ALPHA, composite, fmt, load  # noqa: E402

FIRM = "urgency"
PREEMPT = "urgency+preempt"
REAUCTION = "urgency+reauction"
PR = "urgency+preempt_reauction"
THRESHOLD = 1.0
SHARES = ("share_idle", "share_moving", "share_inspecting", "share_charging")
# Set B (ADR 0021 §3): seeds 1-20 of each, `anomaly` taken from robustness_pr only so
# no point is counted twice.
HELD_OUT = (
    ("robustness_pr", None),
    ("prior_commitment", ("anomaly_spare", "anomaly_sparse", "anomaly_scarce")),
)


def queue_ratio(runs_dir: Path, scenario: str, seeds: set[int]) -> float:
    """W/S of the firm runs at one point."""
    waits, services = [], []
    for seed in sorted(seeds):
        tasks = pd.read_csv(runs_dir / f"{scenario}__{FIRM}__s{seed}" / "tasks.csv",
                            usecols=["status", "wait_ticks", "service_ticks"])
        done = tasks[tasks.status == "done"]
        waits.append(done.wait_ticks.mean())
        services.append(done.service_ticks.mean())
    return float(np.mean(waits) / np.mean(services))


def points(runs_dir: Path, scenarios: tuple[str, ...] | None, seeds: range) -> pd.DataFrame:
    df = load(runs_dir)
    df = df[df.seed.isin(seeds)]
    rows = []
    for sc in scenarios or tuple(df.scenario.unique()):
        block = df[df.scenario == sc]
        g = composite(df, sc, PREEMPT, REAUCTION)
        pr = composite(df, sc, PR, REAUCTION)
        firm = block[block.policy == FIRM][list(SHARES)].mean()
        gap = max(float((block[block.policy == p][list(SHARES)].mean() - firm).abs().max())
                  for p in set(block.policy) - {FIRM}) * 100.0
        rows.append({
            "point": sc, "campaign": runs_dir.name,
            "ws": queue_ratio(runs_dir, sc, set(block[block.policy == FIRM].seed)),
            "g": g["pct"], "g_p": g["p"], "g_fmt": fmt(g),
            "pr": pr["pct"], "pr_p": pr["p"], "pr_fmt": fmt(pr),
            "grounded": int(block.drones_grounded.sum()), "share_gap": gap, "n": g["n"],
        })
    return pd.DataFrame(rows).sort_values("ws").reset_index(drop=True)


def misses(pts: pd.DataFrame) -> pd.DataFrame:
    """Significant points whose sign the fixed threshold gets wrong."""
    sig = pts[pts.g_p < ALPHA]
    return sig[(sig.ws > THRESHOLD) != (sig.g < 0)]


def table(pts: pd.DataFrame) -> list[str]:
    lines = ["| Point | W/S | predicts | g (preempt vs reauction) | PR vs reauction "
             "| grounded | max share gap (pts) | n |", "|---|---|---|---|---|---|---|---|"]
    for r in pts.itertuples():
        call = "preempt" if r.ws > THRESHOLD else "reauction"
        lines.append(f"| `{r.point}` | {r.ws:.2f} | {call} | {r.g_fmt} | {r.pr_fmt} "
                     f"| {r.grounded} | {r.share_gap:.1f} | {r.n} |")
    return lines


def figure(a: pd.DataFrame, b: pd.DataFrame, out_dir: Path) -> None:
    _style()
    fig, ax = plt.subplots(figsize=(4.6, 3.2))
    ax.axhline(0, color="0.4", lw=0.8)
    ax.axvline(THRESHOLD, color="0.4", lw=0.8, ls="--")
    ax.scatter(a.ws, a.g, s=22, color="C0", label="A: fresh points")
    ax.scatter(b.ws, b.g, s=22, facecolors="none", edgecolors="C1",
               label="B: held-out points")
    ax.set_xscale("log")
    ax.set_xlabel("W/S of the firm fleet (wait / service), log scale")
    ax.set_ylabel("preempt vs re-auction, composite %")
    ax.text(THRESHOLD * 1.08, ax.get_ylim()[1] * 0.9, "W = S", fontsize=8, color="0.3")
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    _save(fig, out_dir, "regime_map")


def report(a: pd.DataFrame, b: pd.DataFrame) -> list[str]:
    lines = ["# Item 19: does W/S predict the regime map? (ADR 0021; composite, paired by "
             "seed, * p < 0.05)", "", "## Set A: fresh points (`regime_map/`)", "",
             *table(a), "", "## Set B: held-out existing points", "", *table(b), ""]

    miss_a = misses(a)
    h10a = len(miss_a) <= 1
    rho, p = stats.spearmanr(a.ws, a.g)
    h10b = rho <= -0.8
    miss_b = misses(b)
    h10c = len(miss_b) <= 1
    high, low = a[a.ws > THRESHOLD], a[a.ws < 0.5]
    h10d = bool(((high.pr < 0) & (high.pr_p < ALPHA)).all() and (low.pr.abs() <= 2.0).all())
    flagged = a[(a.grounded > 0) | (a.share_gap > 5.0)]
    h10e = flagged.empty

    def verdict(ok: bool) -> str:
        return "passes" if ok else "fails"

    def named(rows: pd.DataFrame) -> str:
        return ", ".join(f"`{r}`" for r in rows.point) or "none"

    lines += [
        f"**H11a {verdict(h10a)}**: {int((a.g_p < ALPHA).sum())}/{len(a)} points significant, "
        f"misses: {named(miss_a)}.",
        f"**H11b {verdict(h10b)}**: Spearman(W/S, g) = {rho:.3f} (p {p:.2g}).",
        f"**H11c {verdict(h10c)}**: {int((b.g_p < ALPHA).sum())}/{len(b)} points significant, "
        f"misses: {named(miss_b)}.",
        f"**H11d {verdict(h10d)}**: W/S > 1 at {named(high)}; W/S < 0.5 at {named(low)}.",
        f"**H11e {verdict(h10e)}**: flagged: {named(flagged)}.",
    ]
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", type=Path, default=Path("data/runs"))
    args = parser.parse_args()
    seeds = range(1, 21)
    a = points(args.root / "regime_map", None, seeds)
    b = pd.concat([points(args.root / name, scs, seeds) for name, scs in HELD_OUT],
                  ignore_index=True).sort_values("ws").reset_index(drop=True)
    out_dir = args.root / "regime_map"
    lines = report(a, b)
    (out_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")
    pd.concat([a.assign(set="A"), b.assign(set="B")]).to_csv(out_dir / "points.csv",
                                                             index=False)
    figure(a, b, out_dir)
    _print("\n".join(lines))
    _print(f"\nwritten: {out_dir / 'report.md'}")


if __name__ == "__main__":
    main()
