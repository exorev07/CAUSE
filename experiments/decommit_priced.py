"""ADR 0023 readout: does the cost-aware two-sided rule follow the best mode along the cost axis?

Reads `data/runs/decommit_priced/` (`urgency+preempt_reauction_cost`), pairs it by seed with
`data/runs/decommit_cost/` (firm and the four cost-blind modes) and `data/runs/decommit_keep/`
(`preempt_reauction_keep`), and tests H12a-f exactly as pre-registered in
`configs/decommit_priced.yaml` (2026-11-11, before the runs):

- H12a  k = 0: composite vs preempt_reauction < +3% in both regimes.
- H12b  beats firm (mean < 0, p < 0.05) at every k <= 20, both regimes.
- H12c  composite vs firm < +5% at every k, both regimes.
- H12d  beats preempt_reauction (mean < 0, p < 0.05) at every k >= 40, both regimes.
- H12e  composite vs the best of the six existing modes at each point < +3%, all 14 points.
- H12f  no drone grounded.

    python experiments/decommit_priced.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print  # noqa: E402
from decommit import (  # noqa: E402
    FIRM,
    KEEP,
    MODES,
    PR,
    REGIMES,
    figure,
    scenarios_by_k,
    short,
    wins,
    with_cost,
)
from prior import composite, fmt, load  # noqa: E402

COST = "urgency+preempt_reauction_cost"
EXISTING = (FIRM, *MODES, KEEP)


def per_task(df: pd.DataFrame, sc: str, mode: str, col: str) -> float:
    return float(df[(df.scenario == sc) & (df.policy == mode)][col].mean())


def report(df: pd.DataFrame) -> tuple[list[str], dict[str, dict[str, list[dict]]]]:
    lines = ["# ADR 0023: cost-aware two-sided commitment (`preempt_reauction_cost`)", "",
             "Composite % change, paired by seed, n = 20, * p < 0.05. 'oracle' = the best of "
             "the six existing modes at that point (lowest mean composite vs firm).", ""]
    ok = {h: True for h in ("a", "b", "c", "d", "e")}
    misses: dict[str, list[str]] = {h: [] for h in ok}
    curves: dict[str, dict[str, list[dict]]] = {}
    for regime in REGIMES:
        lines += [f"## `{regime}`", "",
                  "| k | vs firm | vs two-sided | vs oracle (which) | two-sided vs firm "
                  "| realloc/task (cost / two-sided) | completion (cost / two-sided) |",
                  "|---|---|---|---|---|---|---|"]
        curves[regime] = {m: [] for m in (PR, KEEP, COST)}
        for k, sc in scenarios_by_k(df, regime):
            vf = composite(df, sc, COST, FIRM)
            vpr = composite(df, sc, COST, PR)
            best = min(EXISTING, key=lambda m: 0.0 if m == FIRM
                       else composite(df, sc, m, FIRM)["pct"])
            vo = composite(df, sc, COST, best) if best != FIRM else vf
            prf = composite(df, sc, PR, FIRM)
            for m in curves[regime]:
                curves[regime][m].append({"k": k, **composite(df, sc, m, FIRM)})
            name = short(best) if best != FIRM else "firm"
            lines.append(
                f"| {k} | {fmt(vf)} | {fmt(vpr)} | {fmt(vo)} ({name})"
                f" | {fmt(prf)} | {per_task(df, sc, COST, 'reallocations_per_task'):.2f} / "
                f"{per_task(df, sc, PR, 'reallocations_per_task'):.2f} | "
                f"{per_task(df, sc, COST, 'completion_rate'):.3f} / "
                f"{per_task(df, sc, PR, 'completion_rate'):.3f} |")
            tag = f"{regime} k={k}"
            if k == 0 and not vpr["pct"] < 3.0:
                ok["a"] = False
                misses["a"].append(tag)
            if k <= 20 and not wins(vf):
                ok["b"] = False
                misses["b"].append(f"{tag} ({fmt(vf)})")
            if not vf["pct"] < 5.0:
                ok["c"] = False
                misses["c"].append(f"{tag} ({fmt(vf)})")
            if k >= 40 and not wins(vpr):
                ok["d"] = False
                misses["d"].append(f"{tag} ({fmt(vpr)})")
            if not vo["pct"] < 3.0:
                ok["e"] = False
                misses["e"].append(f"{tag} ({fmt(vo)})")
        lines.append("")

    mine = df[df.policy == COST]
    grounded = int(mine["drones_grounded"].fillna(0).sum())
    ok["f"] = grounded == 0
    misses["f"] = [f"{grounded} grounded"] if grounded else []
    text = {"a": "k = 0 within +3% of the two-sided rule",
            "b": "beats firm at every k <= 20",
            "c": "within +5% of firm at every k",
            "d": "beats the two-sided rule at every k >= 40",
            "e": "within +3% of the per-point oracle at all 14 points",
            "f": "no drone grounded"}
    lines += ["## Hypotheses", ""]
    for h, desc in text.items():
        miss = f" Misses: {', '.join(misses[h])}." if misses[h] else ""
        lines.append(f"- **H12{h} {'passes' if ok[h] else 'FAILS'}**: {desc}.{miss}")
    return lines, curves


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("data/runs/decommit_priced"))
    parser.add_argument("--ref", type=Path, default=Path("data/runs/decommit_cost"))
    parser.add_argument("--keep", type=Path, default=Path("data/runs/decommit_keep"))
    args = parser.parse_args()
    df = pd.concat([with_cost(load(p), p) for p in (args.ref, args.keep, args.runs)],
                   ignore_index=True)
    lines, curves = report(df)
    out_dir = args.runs / "analysis"
    out_dir.mkdir(parents=True, exist_ok=True)
    figure(curves, out_dir)
    out = args.runs / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    _print("\n".join(lines))
    _print(f"\nwritten: {out}, {out_dir / 'decommit_cost.png'}")


if __name__ == "__main__":
    main()
