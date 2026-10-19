"""Targeted cross-checks: the pre-registered gate (Finding 36).

Reads a campaign built from `configs/trust_targeted.yaml` (ADR 0012 section 11;
thresholds committed before any code, 47aaaf1).

1. Bitcheck: every `none` and `full05` run must equal its twin in `--reference`
   (`trust_readings/`) on every summary field the reference has.
2. The gate: saturated world, k=1-2 pooled, the section 9 thresholds, for
   tgt03 / tgt05 (graded) / tgt10 / oracle05 (ceiling) / full05 (reference).
3. H2 (time to flag >= 30% below full05), H3 (k=0 latency within 1 point of
   full05), H4 (spare world, tgt05 flags >= 80%).

Metric definitions as in `trust_readings.py` (Finding 25).

    python experiments/trust_targeted.py --runs data/runs/trust_targeted \
        --reference data/runs/trust_readings
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print  # noqa: E402
from trust_readings import load_runs, paired  # noqa: E402

SKIP = {"run_id", "wall_seconds"}
CONDS = ("full05", "tgt03", "tgt05", "tgt10", "oracle05")
NAMES = ["flagged >= 80%", "median ttf <= 600", "false alerts <= 0.1", "latency <= +10%",
         "false clears >= 30% fewer"]


def bitcheck(runs: Path, reference: Path) -> list[str]:
    out, bad, compared = [], 0, 0
    for f in sorted(runs.glob("*/summary.json")):
        s = json.loads(f.read_text(encoding="utf-8"))
        if s["scenario"].split("_")[1] not in ("none", "full05"):
            continue
        ref = json.loads((reference / f.parent.name / "summary.json").read_text(encoding="utf-8"))
        # Summary fields added since (comms, reservations) are absent from the
        # reference; every field it does have must match exactly.
        diffs = {k: (v, s.get(k)) for k, v in ref.items() if k not in SKIP and s.get(k) != v}
        compared += 1
        if diffs:
            bad += 1
            out.append(f"BITCHECK DIFF {f.parent.name} {diffs}")
    verdict = "PASS" if compared and not bad else "FAIL"
    out.append(f"BITCHECK vs reference: {compared} compared, {bad} differ -> {verdict}")
    return out


def gate(df: pd.DataFrame, world: str, cond: str, ks: tuple[int, ...] = (1, 2)) -> dict[str, Any]:
    sub = df[(df.world == world) & df.k.isin(ks) & (df.cond == cond)]
    lat, lat_p = paired(df, world, list(ks), cond, "lat")
    fc, fc_p = paired(df, world, list(ks), cond, "false_clears")
    res: dict[str, Any] = dict(
        flagged=sub.flagged_share.mean(), ttf=sub.time_to_flag.median(),
        false_alerts=sub.false_alerts.mean(), false_clears=fc, fc_p=fc_p, lat=lat, lat_p=lat_p,
        verify=sub.verify.mean(),
    )
    res["checks"] = [
        res["flagged"] >= 0.8, res["ttf"] <= 600, res["false_alerts"] <= 0.1,
        res["lat"] <= 0.10, res["false_clears"] <= -0.30,
    ]
    return res


def report(df: pd.DataFrame) -> list[str]:
    out = ["\nGate (section 9 thresholds), k=1-2 pooled, 20 seeds:",
           "  world cond      flagged  ttf_med  false_al  false_clears      latency"
           "          verify  passes"]
    results = {}
    for world in ("sat", "spare"):
        for cond in CONDS:
            r = results[world, cond] = gate(df, world, cond)
            tag = " (GRADED)" if (world, cond) == ("sat", "tgt05") else ""
            out.append(
                f"  {world:<5} {cond:<9} {r['flagged']:6.0%}  {r['ttf']:7.0f}"
                f"  {r['false_alerts']:8.2f}  {r['false_clears']:+6.0%} (p={r['fc_p']:.2g})"
                f"  {r['lat']:+6.1%} (p={r['lat_p']:.2g})  {r['verify']:5.0f}"
                f"  {sum(r['checks'])}/5{tag}"
            )

    g = results["sat", "tgt05"]
    out.append("\nH1 (graded: sat, tgt05):")
    out += [f"  {'PASS' if ok else 'FAIL'}  {name}"
            for name, ok in zip(NAMES, g["checks"], strict=True)]

    ref_ttf = results["sat", "full05"]["ttf"]
    h2 = g["ttf"] <= 0.7 * ref_ttf
    out.append(f"\nH2 ttf tgt05 {g['ttf']:.0f} vs full05 {ref_ttf:.0f} "
               f"({g['ttf'] / ref_ttf - 1:+.0%}; need <= -30%): {'PASS' if h2 else 'FAIL'}")
    lat_t, _ = paired(df, "sat", [0], "tgt05", "lat")
    lat_u, _ = paired(df, "sat", [0], "full05", "lat")
    h3 = abs(lat_t - lat_u) <= 0.01
    out.append(f"H3 k=0 latency tgt05 {lat_t:+.1%} vs full05 {lat_u:+.1%} "
               f"(need within 1 point): {'PASS' if h3 else 'FAIL'}")
    h4 = results["spare", "tgt05"]["flagged"]
    out.append(f"H4 spare tgt05 flagged {h4:.0%} (need >= 80%): "
               f"{'PASS' if h4 >= 0.8 else 'FAIL'}")

    out.append("\nHealthy fleet (k=0): false alerts per run, latency vs none")
    for world in ("sat", "spare"):
        for cond in CONDS:
            h = df[(df.world == world) & (df.k == 0) & (df.cond == cond)]
            rel, p = paired(df, world, [0], cond, "lat")
            out.append(f"  {world:<5} {cond:<9} false_alerts {h.false_alerts.mean():.2f}  "
                       f"lat {rel:+.1%} (p={p:.3g})  verify {h.verify.mean():.0f}")

    out.append("\nBy number of faulty drones (saturated): false alerts, median time to flag")
    sat = df[(df.world == "sat") & df.cond.isin(["full05", "tgt05", "oracle05"])]
    by_k = sat.groupby(["cond", "k"]).agg(
        false_alerts=("false_alerts", "mean"),
        runs_with_false_alert=("false_alerts", lambda x: int((x > 0).sum())),
        ttf_med=("time_to_flag", "median"),
    )
    out.append(by_k.round(2).to_string())

    out.append("\nk=3 (descriptive): flagged, ttf, false alerts")
    for world in ("sat", "spare"):
        for cond in ("full05", "tgt05", "oracle05"):
            r = gate(df, world, cond, ks=(3,))
            out.append(f"  {world:<5} {cond:<9} {r['flagged']:.0%}  {r['ttf']:.0f}"
                       f"  {r['false_alerts']:.2f}")
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True,
                        help="the trust_readings campaign the none/full05 runs must equal")
    args = parser.parse_args()

    df = load_runs(args.runs)
    out_dir = args.runs / "analysis"
    out_dir.mkdir(exist_ok=True)
    df.to_csv(out_dir / "trust_runs.csv", index=False)
    lines = [f"{len(df)} runs"] + bitcheck(args.runs, args.reference) + report(df)
    text = "\n".join(lines)
    (out_dir / "trust_targeted.txt").write_text(text + "\n", encoding="utf-8")
    _print(text)


if __name__ == "__main__":
    main()
