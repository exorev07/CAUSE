"""Roadmap item 16 readout: is `preempt_reauction` robust, and does it survive noisy bids?

Reads `data/runs/robustness_pr/` and tests H6a-H7c exactly as pre-registered in
`configs/robustness_pr.yaml` (2026-11-07, before the runs):

- H6a  beats `urgency+preempt` on the composite (mean < 0, p < 0.05) at all
       seven robustness points.
- H6b  beats firm `urgency` on the composite at all seven.
- H6c  no drone grounded anywhere; drone-state shares within 5 points of firm
       `urgency`'s at every point (else the point is flagged before reading).
- H7a  beats firm `urgency` on the composite at both noise levels.
- H7b  re-auction modes' reallocations per task rise with noise (0 < 0.1 < 0.3).
- H7c  the composite advantage over `preempt` shrinks with noise.

The composite and the pairing are ADR 0019's (`prior.composite`).

    python experiments/robust.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print  # noqa: E402
from prior import ALPHA, composite, fmt, load  # noqa: E402

ROBUST = ("rate_005", "rate_02", "spike_low", "spike_high", "fleet_5", "fleet_15", "load_80")
NOISE = (("anomaly", 0.0), ("noise_10", 0.1), ("noise_30", 0.3))
PR = "urgency+preempt_reauction"
PREEMPT = "urgency+preempt"
REAUCTION = "urgency+reauction"
FIRM = "urgency"
SHARES = ("share_idle", "share_moving", "share_inspecting", "share_charging")


def wins(r: dict[str, float]) -> bool:
    return r["pct"] < 0 and r["p"] < ALPHA


def share_gap(df: pd.DataFrame, scenario: str) -> float:
    """Largest drone-state share difference, in points, between PR and firm."""
    block = df[df.scenario == scenario]
    a = block[block.policy == PR][list(SHARES)].mean()
    b = block[block.policy == FIRM][list(SHARES)].mean()
    return float((a - b).abs().max() * 100.0)


def report(df: pd.DataFrame) -> list[str]:
    lines = ["# Item 16: robustness of `preempt_reauction` (composite, paired by seed, "
             "* p < 0.05)", "",
             "| Point | vs preempt | vs reauction | vs firm | realloc/task | grounded "
             "| max share gap (pts) | n |",
             "|---|---|---|---|---|---|---|---|"]
    h6a = h6b = h6c = True
    flagged: list[str] = []
    points = (*ROBUST, *(s for s, _ in NOISE))
    for sc in points:
        vp = composite(df, sc, PR, PREEMPT)
        vr = composite(df, sc, PR, REAUCTION)
        vf = composite(df, sc, PR, FIRM)
        block = df[df.scenario == sc]
        realloc = block[block.policy == PR]["reallocations_per_task"].mean()
        grounded = int(block["drones_grounded"].fillna(0).sum())
        gap = share_gap(df, sc)
        if sc in ROBUST:
            h6a &= wins(vp)
            h6b &= wins(vf)
        if grounded or gap > 5.0:
            h6c = False
            flagged.append(sc)
        lines.append(f"| {sc} | {fmt(vp)} | {fmt(vr)} | {fmt(vf)} | {realloc:.3f} "
                     f"| {grounded} | {gap:.1f} | {vf['n']} |")

    h7a = all(wins(composite(df, s, PR, FIRM)) for s, _ in NOISE[1:])
    realloc = {
        mode: [df[(df.scenario == s) & (df.policy == mode)]["reallocations_per_task"].mean()
               for s, _ in NOISE]
        for mode in (REAUCTION, PR)
    }
    h7b = all(v[0] < v[1] < v[2] for v in realloc.values())
    adv = [composite(df, s, PR, PREEMPT)["pct"] for s, _ in NOISE]
    h7c = adv[0] < adv[1] < adv[2]

    def verdict(ok: bool) -> str:
        return "passes" if ok else "FAILS"

    lines += [
        "",
        f"**H6a {verdict(h6a)}**: beats preempt at all seven robustness points.",
        f"**H6b {verdict(h6b)}**: beats firm at all seven robustness points.",
        f"**H6c {verdict(h6c)}**: no grounding, shares within 5 points of firm"
        + (f" (flagged: {', '.join(flagged)})." if flagged else "."),
        f"**H7a {verdict(h7a)}**: beats firm at both noise levels.",
        f"**H7b {verdict(h7b)}**: realloc/task by sigma 0 / 0.1 / 0.3: "
        + "; ".join(f"{m.split('+')[1]} " + " / ".join(f"{x:.3f}" for x in v)
                    for m, v in realloc.items()) + ".",
        f"**H7c {verdict(h7c)}**: composite vs preempt by sigma: "
        + " / ".join(f"{x:+.1f}%" for x in adv)
        + (" (sign flip at 0.3: the two-sided rule does not survive high noise)."
           if adv[2] > 0 else "."),
        "",
    ]
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("data/runs/robustness_pr"))
    args = parser.parse_args()
    lines = report(load(args.runs))
    out = args.runs / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    _print("\n".join(lines))
    _print(f"\nwritten: {out}")


if __name__ == "__main__":
    main()
