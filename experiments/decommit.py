"""Roadmap item 18 readout: where does firm commitment start winning as decommits get costly?

Reads `data/runs/decommit_cost/` and tests H9a-H9e exactly as pre-registered in
`configs/decommit_cost.yaml` (2026-11-07, before the runs):

- H9a  at k = 0 `preempt_reauction` beats firm in both regimes (Finding 44).
- H9b  every decommitting mode's composite vs firm erodes with k (Spearman rho >= 0.8).
- H9c  k*(reauction) <= k*(preempt_reauction) <= k*(preempt) in both regimes, where k* is
       the smallest k at which the mode no longer beats firm.
- H9d  Pinhey: preempt_reserve vs preempt falls with k (rho < 0) and wins at some k, in one
       regime at least.
- H9e  no drone grounded anywhere.

If `data/runs/decommit_keep/` exists, its `preempt_reauction_keep` runs (re-auction never
reopens urgent work) are paired by seed with these and tested on H10a-e, pre-registered in
`configs/decommit_keep.yaml`. They never enter the H9 tables.

Each run's k comes from its own `config.json`, never from the scenario name; its regime is
the scenario name up to `_k`. The composite and the pairing are ADR 0019's
(`prior.composite`).

    python experiments/decommit.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import pandas as pd
from scipy import stats

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print, _save, _style  # noqa: E402
from prior import ALPHA, composite, fmt, load  # noqa: E402

REGIMES = ("anomaly", "anomaly_spare")
FIRM = "urgency"
PREEMPT = "urgency+preempt"
RESERVE = "urgency+preempt_reserve"
REAUCTION = "urgency+reauction"
PR = "urgency+preempt_reauction"
KEEP = "urgency+preempt_reauction_keep"
MODES = (PREEMPT, RESERVE, REAUCTION, PR)
NEVER = 10**9  # k* for a mode that still beats firm at the largest k
YLIM = (-30.0, 60.0)  # composite % shown in the figure


def short(mode: str) -> str:
    return mode.split("+", 1)[1]


def wins(r: dict[str, float]) -> bool:
    return r["pct"] < 0 and r["p"] < ALPHA


def with_cost(df: pd.DataFrame, runs: Path) -> pd.DataFrame:
    """Add k, regime and the held share of drone time, read from each run's own files."""
    extra = []
    for path in sorted(runs.glob("*/summary.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        cfg = json.loads((path.parent / "config.json").read_text(encoding="utf-8"))
        k = cfg["commitment"]["decommit_cost_ticks"]
        drone_ticks = cfg["drones"]["count"] * s["ticks"]
        extra.append({"scenario": s["scenario"], "policy": s["policy"], "seed": s["seed"],
                      "k": k, "held_share": s["decommit_held_ticks"] / drone_ticks})
    out = df.merge(pd.DataFrame(extra), on=["scenario", "policy", "seed"])
    out["regime"] = out["scenario"].str.replace(r"_k\d+$", "", regex=True)
    return out


def scenarios_by_k(df: pd.DataFrame, regime: str) -> list[tuple[int, str]]:
    block = df[df.regime == regime][["k", "scenario"]].drop_duplicates()
    return sorted(zip(block.k, block.scenario, strict=True))


def report(df: pd.DataFrame) -> tuple[list[str], dict[str, dict[str, list[dict]]]]:
    curves: dict[str, dict[str, list[dict]]] = {}
    lines = ["# Item 18: decommitment cost sweep (composite vs firm `urgency`, paired by seed, "
             "* p < 0.05)", ""]
    kstar: dict[tuple[str, str], int] = {}
    rho: dict[tuple[str, str], float] = {}
    pinhey: dict[str, tuple[float, bool]] = {}
    h9a = True
    for regime in REGIMES:
        points = scenarios_by_k(df, regime)
        ks = [k for k, _ in points]
        lines += [f"## {regime}", "",
                  "| k | " + " | ".join(short(m) for m in MODES)
                  + " | reserve vs preempt | best | realloc/task (" + ", ".join(
                      short(m) for m in MODES) + ") | held share (pr) |",
                  "|---" * (len(MODES) + 5) + "|"]
        curves[regime] = {m: [] for m in MODES}
        res_vs_pre = []
        for k, sc in points:
            row = {m: composite(df, sc, m, FIRM) for m in MODES}
            for m in MODES:
                curves[regime][m].append({"k": k, **row[m]})
            rvp = composite(df, sc, RESERVE, PREEMPT)
            res_vs_pre.append(rvp)
            winners = [m for m in MODES if wins(row[m])]
            best = short(min(winners, key=lambda m: row[m]["pct"])) if winners else "firm"
            block = df[df.scenario == sc]
            realloc = ", ".join(
                f"{block[block.policy == m]['reallocations_per_task'].mean():.3f}" for m in MODES)
            held = block[block.policy == PR]["held_share"].mean() * 100.0
            lines.append(f"| {k} | " + " | ".join(fmt(row[m]) for m in MODES)
                         + f" | {fmt(rvp)} | {best} | {realloc} | {held:.1f}% |")
            if k == 0:
                h9a &= wins(row[PR])
        for m in MODES:
            pcts = [c["pct"] for c in curves[regime][m]]
            rho[(regime, m)] = float(stats.spearmanr(ks, pcts).statistic)
            kstar[(regime, m)] = next(
                (c["k"] for c in curves[regime][m] if not wins(c)), NEVER)
        pinhey[regime] = (float(stats.spearmanr(ks, [r["pct"] for r in res_vs_pre]).statistic),
                          any(wins(r) for r in res_vs_pre))
        firm_best = next((k for (k, sc) in points
                          if not any(wins(composite(df, sc, m, FIRM)) for m in MODES)), None)
        lines += ["", f"Firm is best (no mode beats it) from k = "
                  f"{firm_best if firm_best is not None else '> ' + str(ks[-1])}.", ""]

    def ks(v: int) -> str:
        return "> max" if v == NEVER else str(v)

    h9b = all(r >= 0.8 for r in rho.values())
    h9c = all(kstar[(g, REAUCTION)] <= kstar[(g, PR)] <= kstar[(g, PREEMPT)] for g in REGIMES)
    h9d = any(r < 0 and won for r, won in pinhey.values())
    grounded = int(df["drones_grounded"].fillna(0).sum())
    flagged = sorted(df[df["drones_grounded"].fillna(0) > 0]["scenario"].unique())
    h9e = grounded == 0

    def verdict(ok: bool) -> str:
        return "passes" if ok else "FAILS"

    lines += [
        "## Hypotheses", "",
        f"**H9a {verdict(h9a)}**: preempt_reauction beats firm at k = 0 in both regimes.",
        f"**H9b {verdict(h9b)}**: Spearman rho(k, composite vs firm): " + "; ".join(
            f"{g} " + ", ".join(f"{short(m)} {rho[(g, m)]:+.2f}" for m in MODES)
            for g in REGIMES) + ".",
        f"**H9c {verdict(h9c)}**: k* (reauction <= preempt_reauction <= preempt): " + "; ".join(
            f"{g} " + ", ".join(f"{short(m)} {ks(kstar[(g, m)])}" for m in MODES)
            for g in REGIMES) + ".",
        f"**H9d {verdict(h9d)}**: reserve vs preempt, rho(k) and wins at some k: " + "; ".join(
            f"{g} {r:+.2f} / {'yes' if won else 'no'}" for g, (r, won) in pinhey.items()) + ".",
        f"**H9e {verdict(h9e)}**: {grounded} drones grounded"
        + (f" (flagged: {', '.join(flagged)})." if flagged else "."),
        "",
    ]
    return lines, curves


def keep_report(df: pd.DataFrame) -> list[str]:
    """H10a-e: does keeping urgent claims out of re-auction break Finding 47's loop?"""
    others = (FIRM, PR, PREEMPT, REAUCTION)
    lines = ["## Follow-up: `preempt_reauction_keep` (composite, paired by seed, * p < 0.05)", "",
             "| regime | k | vs firm | vs preempt_reauction | vs preempt | vs reauction "
             "| realloc/task (keep vs pr) | best of all six |", "|---" * 8 + "|"]
    kstar: dict[tuple[str, str], int] = {}
    h10a = h10b = h10d = True
    ratio = {}
    for regime in REGIMES:
        for mode in (KEEP, PR):
            kstar[(regime, mode)] = next(
                (k for k, sc in scenarios_by_k(df, regime)
                 if not wins(composite(df, sc, mode, FIRM))), NEVER)
        realloc = {}
        for k, sc in scenarios_by_k(df, regime):
            r = {m: composite(df, sc, KEEP, m) for m in others}
            block = df[df.scenario == sc]
            rk, rp = (block[block.policy == m]["reallocations_per_task"].mean() for m in (KEEP, PR))
            realloc[k] = rk
            vs_firm = {m: composite(df, sc, m, FIRM) for m in (*MODES, KEEP)}
            winners = [m for m in vs_firm if wins(vs_firm[m])]
            best = short(min(winners, key=lambda m: vs_firm[m]["pct"])) if winners else "firm"
            lines.append(f"| {regime} | {k} | " + " | ".join(fmt(r[m]) for m in others)
                         + f" | {rk:.3f} vs {rp:.3f} | {best} |")
            if k == 0:
                h10a &= wins(r[FIRM])
                h10b &= r[PR]["pct"] < 2.0
            if regime == "anomaly" and k >= 10:
                h10d &= wins(r[PR])
        ratio[regime] = realloc[40] / realloc[0]
    h10c = ratio["anomaly"] <= 1.5
    h10e = (all(kstar[(g, KEEP)] >= kstar[(g, PR)] for g in REGIMES)
            and kstar[("anomaly", KEEP)] > kstar[("anomaly", PR)])

    def ks(v: int) -> str:
        return "> max" if v == NEVER else str(v)

    def verdict(ok: bool) -> str:
        return "passes" if ok else "FAILS"

    lines += [
        "",
        f"**H10a {verdict(h10a)}**: beats firm at k = 0 in both regimes.",
        f"**H10b {verdict(h10b)}**: at k = 0, composite vs preempt_reauction < +2% in both.",
        f"**H10c {verdict(h10c)}**: realloc/task k = 40 / k = 0: " + ", ".join(
            f"{g} {r:.2f}x" for g, r in ratio.items()) + " (bar 1.5x, anomaly).",
        f"**H10d {verdict(h10d)}**: beats preempt_reauction at every k >= 10 in anomaly.",
        f"**H10e {verdict(h10e)}**: k* vs firm, keep / preempt_reauction: " + "; ".join(
            f"{g} {ks(kstar[(g, KEEP)])} / {ks(kstar[(g, PR)])}" for g in REGIMES) + ".",
        "",
    ]
    return lines


def figure(curves: dict[str, dict[str, list[dict]]], out_dir: Path) -> None:
    """Composite vs firm by k, one panel per regime: the crossover is where a curve meets 0."""
    _style()
    fig, axes = plt.subplots(1, len(curves), figsize=(9, 3.2), squeeze=False, sharey=True)
    for ax, (regime, modes) in zip(axes[0], curves.items(), strict=True):
        for mode, pts in modes.items():
            ks = [p["k"] for p in pts]
            # k = 0 cannot sit on a log axis; symlog keeps it, linear below 5.
            ax.errorbar(ks, [p["pct"] for p in pts], yerr=[p["ci"] for p in pts],
                        marker="o", ms=3, capsize=2, label=short(mode))
        ax.axhline(0.0, color="0.3", lw=0.8)
        # The crossover is near 0; the costly tail (up to +450%) would flatten it.
        ax.set_ylim(*YLIM)
        off = [p["pct"] for pts in modes.values() for p in pts if p["pct"] > YLIM[1]]
        if off:
            ax.text(0.02, 0.97, f"off scale above: up to +{max(off):.0f}%",
                    transform=ax.transAxes, fontsize=7, va="top", color="0.4")
        ax.set_xscale("symlog", linthresh=5)
        ax.set_xlim(-0.5, 180)
        ax.set_xticks([0, 5, 10, 20, 40, 80, 160], labels=["0", "5", "10", "20", "40", "80",
                                                           "160"])
        ax.set_title(regime, fontsize=9)
        ax.set_xlabel("decommitment cost k (ticks held)")
    axes[0][0].set_ylabel("composite vs firm (%)\n< 0: better than firm")
    axes[0][-1].legend(fontsize=7, loc="center left")
    fig.tight_layout()
    _save(fig, out_dir, "decommit_cost")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("data/runs/decommit_cost"))
    parser.add_argument("--keep", type=Path, default=Path("data/runs/decommit_keep"))
    args = parser.parse_args()
    df = with_cost(load(args.runs), args.runs)
    if args.keep.exists():
        df = pd.concat([df, with_cost(load(args.keep), args.keep)], ignore_index=True)
    lines, curves = report(df[df.policy != KEEP])
    if KEEP in set(df.policy):
        lines += keep_report(df)
        for regime in REGIMES:
            curves[regime][KEEP] = [{"k": k, **composite(df, sc, KEEP, FIRM)}
                                    for k, sc in scenarios_by_k(df, regime)]
    out_dir = args.runs / "analysis"
    out_dir.mkdir(parents=True, exist_ok=True)
    figure(curves, out_dir)
    out = args.runs / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    _print("\n".join(lines))
    _print(f"\nwritten: {out}, {out_dir / 'decommit_cost.png'}")


if __name__ == "__main__":
    main()
