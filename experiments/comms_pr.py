"""Roadmap item 17 readout: does `preempt_reauction` survive range-limited comms?

Reads `data/runs/comms_pr/` and tests H8a-H8d exactly as pre-registered in ADR
0020 §7 and `configs/comms_pr.yaml` (2026-11-07, before the runs):

- H8a  beats firm `urgency` on the composite at every quoted point (R = 80, 60,
       40, 60 with dropout), in both worlds.
- H8b  at R = 60 its gain over firm is at least half its full-comms gain.
- H8c  `anomaly_spare`: beats `urgency+preempt` at every quoted point;
       `anomaly`: never significantly worse than it.
- H8d  no drone grounded; drone-state shares within 5 points of firm's.

The composite and the pairing are ADR 0019's (`prior.composite`).

    python experiments/comms_pr.py
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print  # noqa: E402
from prior import ALPHA, composite, fmt, load  # noqa: E402
from robust import FIRM, PR, PREEMPT, REAUCTION, SHARES  # noqa: E402

WORLDS = ("anomaly", "anomaly_spare")
QUOTED = ("_r80", "_r60", "_r40", "_r60_drop")
POINTS = ("", "_r80", "_r60", "_r40", "_r60_drop", "_r25")
LABEL = {"": "full", "_r80": "R=80", "_r60": "R=60", "_r40": "R=40",
         "_r60_drop": "R=60 drop 0.2", "_r25": "R=25"}


def wins(r: dict[str, float]) -> bool:
    return r["pct"] < 0 and r["p"] < ALPHA


def loses(r: dict[str, float]) -> bool:
    return r["pct"] > 0 and r["p"] < ALPHA


def comms_counts(runs_dir: Path) -> pd.DataFrame:
    """Per-run conflict and duplicate counts, which `prior.load` does not read."""
    rows = []
    for path in sorted(runs_dir.glob("*/summary.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        done = s.get("tasks_completed") or 0
        rows.append({
            "scenario": s["scenario"], "policy": s["policy"], "seed": s["seed"],
            "conflicts_per_task": s.get("conflicting_awards", 0) / done if done else None,
            "duplicates_per_task": s.get("duplicate_inspections", 0) / done if done else None,
            "out_of_contact": s.get("comms_out_of_contact_share", 0.0),
        })
    return pd.DataFrame(rows)


def share_gap(df: pd.DataFrame, scenario: str) -> float:
    block = df[df.scenario == scenario]
    a = block[block.policy == PR][list(SHARES)].mean()
    b = block[block.policy == FIRM][list(SHARES)].mean()
    return float((a - b).abs().max() * 100.0)


def report(df: pd.DataFrame, counts: pd.DataFrame) -> list[str]:
    lines = ["# Item 17: `preempt_reauction` under range-limited comms "
             "(composite, paired by seed, * p < 0.05)", ""]
    h8a = h8b = h8c = h8d = True
    flagged: list[str] = []
    notes: list[str] = []
    for world in WORLDS:
        lines += [f"## `{world}`", "",
                  "| Point | out of contact | PR vs firm | PR vs preempt | PR vs reauction "
                  "| preempt vs firm | reauction vs preempt | realloc/task PR "
                  "| conflicts/task PR (preempt) | duplicates/task PR (preempt) "
                  "| grounded | max share gap | n |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for pt in POINTS:
            sc = world + pt
            vf = composite(df, sc, PR, FIRM)
            vp = composite(df, sc, PR, PREEMPT)
            vr = composite(df, sc, PR, REAUCTION)
            pf = composite(df, sc, PREEMPT, FIRM)
            rp = composite(df, sc, REAUCTION, PREEMPT)
            block = df[df.scenario == sc]
            cblock = counts[counts.scenario == sc]

            def mean(frame: pd.DataFrame, policy: str, col: str) -> float:
                return float(frame[frame.policy == policy][col].mean())

            grounded = int(block["drones_grounded"].fillna(0).sum())
            gap = share_gap(df, sc)
            if pt in QUOTED:
                h8a &= wins(vf)
                h8c &= wins(vp) if world == "anomaly_spare" else not loses(vp)
            if grounded or gap > 5.0:
                h8d = False
                flagged.append(sc)
            lines.append(
                f"| {LABEL[pt]} | {mean(cblock, PR, 'out_of_contact'):.0%} | {fmt(vf)} "
                f"| {fmt(vp)} | {fmt(vr)} | {fmt(pf)} | {fmt(rp)} "
                f"| {mean(block, PR, 'reallocations_per_task'):.3f} "
                f"| {mean(cblock, PR, 'conflicts_per_task'):.3f} "
                f"({mean(cblock, PREEMPT, 'conflicts_per_task'):.3f}) "
                f"| {mean(cblock, PR, 'duplicates_per_task'):.3f} "
                f"({mean(cblock, PREEMPT, 'duplicates_per_task'):.3f}) "
                f"| {grounded} | {gap:.1f} | {vf['n']} |")
        full = composite(df, world, PR, FIRM)["pct"]
        r60 = composite(df, world + "_r60", PR, FIRM)["pct"]
        ok = r60 <= 0.5 * full  # both negative: at least half the gain kept
        h8b &= ok
        notes.append(f"`{world}`: gain over firm {full:+.1f}% full vs {r60:+.1f}% at R = 60 "
                     f"({r60 / full:.2f}x)")
        lines.append("")

    def verdict(ok: bool) -> str:
        return "passes" if ok else "FAILS"

    lines += [
        f"**H8a {verdict(h8a)}**: beats firm at every quoted point in both worlds.",
        f"**H8b {verdict(h8b)}**: at least half the full-comms gain kept at R = 60 ("
        + "; ".join(notes) + ").",
        f"**H8c {verdict(h8c)}**: beats preempt at every quoted point in `anomaly_spare`, "
        "never significantly worse in `anomaly`.",
        f"**H8d {verdict(h8d)}**: no grounding, shares within 5 points of firm"
        + (f" (flagged: {', '.join(flagged)})." if flagged else "."),
        "",
    ]
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("data/runs/comms_pr"))
    args = parser.parse_args()
    lines = report(load(args.runs), comms_counts(args.runs))
    out = args.runs / "report.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    _print("\n".join(lines))
    _print(f"\nwritten: {out}")


if __name__ == "__main__":
    main()
