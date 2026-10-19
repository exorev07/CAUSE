"""Trust with measured readings: the layer ladder and the cost curve (Finding 25).

Reads a campaign built from `configs/trust_readings.yaml` (ADR 0012 section 10).
Scenario names are `<world>_<condition>_f<k>`.

1. Optional bitcheck: the runs that overlap the scratch gate (Finding 24) must
   equal its CSV (`--gate-csv`, kept outside the repo with the gate's runs).
2. Layer ladder at a 10% share: none -> check10 -> bids10 -> full10.
3. Cost curve: full03/05/10/20 against none, latency and detection.

Paired t-tests across seeds, which see the same world (ADR 0007). Time to flag
is the median across runs of each run's mean.

    python experiments/trust_readings.py --runs data/runs/trust_readings
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print  # noqa: E402

ORDER = ["none", "check10", "bids10", "full03", "full05", "full10", "full20"]


def load_runs(runs: Path) -> pd.DataFrame:
    """One row per run with the trust metrics, keyed by world, condition, k, seed."""
    rows = []
    for f in runs.glob("*/summary.json"):
        s = json.loads(f.read_text(encoding="utf-8"))
        world, cond, fk = s["scenario"].split("_")
        rows.append(dict(
            world=world, cond=cond, k=int(fk[1:]), seed=s["seed"],
            flagged_share=(s["faulty_flagged"] / s["faulty_drones"])
            if s["faulty_drones"] else np.nan,
            time_to_flag=s["mean_time_to_flag_ticks"], false_alerts=s["false_alerts"],
            false_clears=s["false_clears"], unfound=s["defects"] - s["defects_found"],
            exposure=s["weighted_defect_exposure_ticks"], lat=s["mean_latency_ticks"],
            anom=s["weighted_anomaly_response_ticks"], verify=s["verification_tasks"],
            done=s["completion_rate"],
        ))
    return pd.DataFrame(rows)


def paired(df: pd.DataFrame, world: str, ks: list[int], cond: str, metric: str,
           base: str = "none") -> tuple[float, float]:
    """Relative change of the pooled mean vs `base`, and the paired-t p-value."""
    a = df[(df.world == world) & df.k.isin(ks) & (df.cond == cond)].sort_values(["k", "seed"])
    b = df[(df.world == world) & df.k.isin(ks) & (df.cond == base)].sort_values(["k", "seed"])
    assert list(zip(a.k, a.seed, strict=True)) == list(zip(b.k, b.seed, strict=True)), cond
    x, y = a[metric].to_numpy(float), b[metric].to_numpy(float)
    rel = x.mean() / y.mean() - 1 if y.mean() else np.nan
    return rel, stats.ttest_rel(x, y).pvalue


def bitcheck(df: pd.DataFrame, gate_csv: Path) -> str:
    ref = pd.read_csv(gate_csv)
    ref["world"] = ref.world.map({"anomaly": "sat", "anomaly_spare": "spare"})
    ref["cond"] = ref.cond.map({"none": "none", "full": "full10"})
    cols = ["false_alerts", "false_clears", "unfound", "lat", "anom", "verify"]
    m = ref.merge(df, on=["world", "cond", "k", "seed"], suffixes=("_ref", ""))
    bad = sum((~np.isclose(m[c + "_ref"], m[c], atol=1e-3)).sum() for c in cols)
    return f"BITCHECK vs scratch gate: {len(m)} rows compared, {bad} mismatching values"


def report(df: pd.DataFrame) -> list[str]:
    out: list[str] = []
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    agg = (
        df.groupby(["world", "k", "cond"])
        .agg(flagged=("flagged_share", "mean"), ttf_med=("time_to_flag", "median"),
             false_alerts=("false_alerts", "mean"), false_clears=("false_clears", "mean"),
             unfound=("unfound", "mean"), exposure=("exposure", "mean"), lat=("lat", "mean"),
             anom=("anom", "mean"), verify=("verify", "mean"), done=("done", "mean"))
        .reset_index()
    )
    agg["cond"] = pd.Categorical(agg.cond, ORDER, ordered=True)
    agg = agg.sort_values(["world", "k", "cond"])
    out.append(agg.round(3).to_string(index=False))

    out.append("\nVs none, k=1-3 pooled (relative change, paired p):")
    for world in ("sat", "spare"):
        for cond in ORDER[1:]:
            parts = []
            for metric in ("false_clears", "unfound", "exposure", "lat", "anom"):
                rel, p = paired(df, world, [1, 2, 3], cond, metric)
                parts.append(f"{metric} {rel:+.1%} (p={p:.3g})")
            out.append(f"  {world:<5} {cond:<8} " + " | ".join(parts))

    out.append("\nHealthy fleet (k=0): false alerts per run, latency cost vs none")
    for world in ("sat", "spare"):
        for cond in ORDER[1:]:
            h = df[(df.world == world) & (df.k == 0) & (df.cond == cond)]
            rel, p = paired(df, world, [0], cond, "lat")
            out.append(f"  {world:<5} {cond:<8} false_alerts {h.false_alerts.mean():.2f}  "
                       f"lat {rel:+.1%} (p={p:.3g})")

    out.append("\nCost curve, full system, k=1-3 pooled:")
    for world in ("sat", "spare"):
        for cond in ("full03", "full05", "full10", "full20"):
            sub = df[(df.world == world) & df.k.isin([1, 2, 3]) & (df.cond == cond)]
            lat, _ = paired(df, world, [1, 2, 3], cond, "lat")
            fc, _ = paired(df, world, [1, 2, 3], cond, "false_clears")
            out.append(
                f"  {world:<5} {cond}: flagged {sub.flagged_share.mean():.2f}  "
                f"ttf median {sub.time_to_flag.median():.0f}  "
                f"false alerts {sub.false_alerts.mean():.2f}  "
                f"false clears {fc:+.1%}  latency {lat:+.1%}  verify {sub.verify.mean():.0f}"
            )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--gate-csv", type=Path, default=None,
                        help="the scratch gate's CSV, to bitcheck the overlapping runs")
    args = parser.parse_args()

    df = load_runs(args.runs)
    out_dir = args.runs / "analysis"
    out_dir.mkdir(exist_ok=True)
    df.to_csv(out_dir / "trust_runs.csv", index=False)
    lines = [f"{len(df)} runs"]
    if args.gate_csv is not None:
        lines.append(bitcheck(df, args.gate_csv))
    lines += report(df)
    text = "\n".join(lines)
    (out_dir / "trust_readings.txt").write_text(text + "\n", encoding="utf-8")
    _print(text)


if __name__ == "__main__":
    main()
