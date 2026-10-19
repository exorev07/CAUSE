"""Preemption dose-response: what each severity bar buys and what it costs.

Reads a campaign built from `configs/preempt_dose.yaml`. Each run's bar comes
from its own `config.json` (`commitment.preempt_min_severity`), never from the
scenario name, and its regime is the scenario name up to `_sev` / `_never`.

Per (regime, bar), over seeds:

- eligible     share of the run's anomalies at or above the bar, measured
- gain kept    (R_never - R_bar) / (R_never - R_0) on weighted anomaly response:
               1.0 is full preemption's benefit, 0.0 is none of it
- tiers        mean response for severe (severity >= SEVERE) and mild
               (< MILD) anomalies, from `anomalies.csv`. An anomaly never answered
               is *censored* at the run's end, not dropped: dropping the slowest
               answers would flatter exactly the bars that leave mild ones waiting.

Tests are paired t-tests against bar 0 by seed: at one seed every bar sees the
same anomaly stream (ADR 0007), so the pairing removes the stream's variance.

    python experiments/dose.py --runs data/runs/preempt_dose
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print, _save, _style, ci95  # noqa: E402

SEVERE = 0.52  # ~top 20% of anomalies by severity
MILD = 0.33  # ~bottom 40%
NEVER = 2.0  # above any possible severity (0.9 x 1.0): no preemption at all
MARGIN = 0.05  # H1/H2 non-inferiority margin, pre-registered in the config
KEEP = 0.90  # the readout: smallest share keeping this much of the gain

METRICS = (
    "eligible_share",
    "preemptions",
    "weighted_anomaly_response_ticks",
    "mean_anomaly_response_ticks",
    "severe_response_ticks",
    "mild_response_ticks",
    "mean_latency_ticks",
    "completion_rate",
    "mean_risk_exposure",
)


def regime_of(scenario: str) -> str:
    for marker in ("_sev", "_never"):
        if marker in scenario:
            return scenario.split(marker)[0]
    return scenario


def tier_means(anomalies: pd.DataFrame, end_tick: int) -> dict[str, float]:
    response = anomalies["response_ticks"].astype(float)
    censored = (end_tick - anomalies["tick"]).astype(float)
    response = response.fillna(censored)
    severe = anomalies["severity"] >= SEVERE
    mild = anomalies["severity"] < MILD
    return {
        "severe_response_ticks": float(response[severe].mean()) if severe.any() else np.nan,
        "mild_response_ticks": float(response[mild].mean()) if mild.any() else np.nan,
    }


def load(runs_dir: Path) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for summary_path in sorted(runs_dir.glob("*/summary.json")):
        run_dir = summary_path.parent
        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        config = json.loads((run_dir / "config.json").read_text(encoding="utf-8"))
        anomalies_csv = run_dir / "anomalies.csv"
        if not anomalies_csv.is_file():
            raise SystemExit(f"{run_dir} has no anomalies.csv -- run on code older than the sweep")
        anomalies = pd.read_csv(anomalies_csv)
        bar = float(config["commitment"]["preempt_min_severity"])
        rows.append({
            "regime": regime_of(summary["scenario"]),
            "bar": bar,
            "seed": summary["seed"],
            "eligible_share": (
                float((anomalies["severity"] >= bar).mean()) if len(anomalies) else np.nan
            ),
            **{k: summary.get(k) for k in METRICS if k in summary},
            **tier_means(anomalies, int(summary["ticks"])),
        })
    if not rows:
        raise SystemExit(f"no runs under {runs_dir}")
    return pd.DataFrame(rows).sort_values(["regime", "bar", "seed"]).reset_index(drop=True)


def aggregate(df: pd.DataFrame) -> pd.DataFrame:
    grouped = df.groupby(["regime", "bar"])
    out = grouped.agg(n=("seed", "count")).reset_index()
    for metric in METRICS:
        means = grouped[metric].mean().rename(f"{metric}_mean")
        cis = grouped[metric].apply(ci95).rename(f"{metric}_ci")
        out = out.merge(means.reset_index(), on=["regime", "bar"])
        out = out.merge(cis.reset_index(), on=["regime", "bar"])

    key = "weighted_anomaly_response_ticks_mean"
    kept = []
    for _, row in out.iterrows():
        block = out[out["regime"] == row["regime"]].set_index("bar")[key]
        full, none = block.get(0.0, np.nan), block.get(NEVER, np.nan)
        kept.append((none - row[key]) / (none - full) if none != full else np.nan)
    out["gain_kept"] = kept
    return out


def paired(df: pd.DataFrame) -> pd.DataFrame:
    """Every bar against bar 0 in its regime, paired by seed."""
    from scipy import stats

    rows: list[dict[str, Any]] = []
    for regime, block in df.groupby("regime"):
        base = block[block["bar"] == 0.0].set_index("seed")
        for bar, group in block.groupby("bar"):
            if bar == 0.0:
                continue
            group = group.set_index("seed")
            seeds = base.index.intersection(group.index)
            for metric in METRICS[1:]:
                a = group.loc[seeds, metric].astype(float)
                b = base.loc[seeds, metric].astype(float)
                ok = a.notna() & b.notna()
                if ok.sum() < 2:
                    continue
                t_stat, p_value = stats.ttest_rel(a[ok], b[ok])
                rows.append({
                    "regime": regime,
                    "bar": bar,
                    "metric": metric,
                    "n": int(ok.sum()),
                    "mean_bar": round(float(a[ok].mean()), 4),
                    "mean_bar0": round(float(b[ok].mean()), 4),
                    "pct_change": (round(float((a[ok].mean() / b[ok].mean() - 1) * 100), 2)
                                   if b[ok].mean() else None),
                    "t": round(float(t_stat), 3) if np.isfinite(t_stat) else None,
                    "p": round(float(p_value), 5) if np.isfinite(p_value) else None,
                })
    return pd.DataFrame(rows)


def hypotheses(agg: pd.DataFrame, tests: pd.DataFrame) -> list[str]:
    """The pre-registered checks from configs/preempt_dose.yaml, verbatim criteria."""
    lines: list[str] = []

    def test(regime: str, bar: float, metric: str) -> pd.Series | None:
        hit = tests[(tests["regime"] == regime) & (tests["bar"] == bar)
                    & (tests["metric"] == metric)]
        return None if hit.empty else hit.iloc[0]

    for regime in sorted(agg["regime"].unique()):
        bars = sorted(b for b in agg[agg["regime"] == regime]["bar"] if 0.0 < b < NEVER)
        h1 = []
        for bar in bars:
            resp = test(regime, bar, "weighted_anomaly_response_ticks")
            pre = test(regime, bar, "preemptions")
            if resp is None or pre is None or pre["p"] is None:
                continue
            within = resp["mean_bar"] <= resp["mean_bar0"] * (1 + MARGIN)
            fewer = pre["mean_bar"] < pre["mean_bar0"] and pre["p"] < 0.05
            if within and fewer:
                h1.append(f"{bar:g} ({resp['pct_change']:+.1f}% response, "
                          f"{pre['pct_change']:+.1f}% preemptions)")
        lines.append(f"- **{regime} H1** {'PASS' if h1 else 'FAIL'}: "
                     + (", ".join(h1) if h1 else "no bar within 5% with fewer preemptions"))

        severe = test(regime, SEVERE, "severe_response_ticks")
        if severe is not None:
            ok = severe["mean_bar"] <= severe["mean_bar0"] * (1 + MARGIN)
            lines.append(f"- **{regime} H2** {'PASS' if ok else 'FAIL'}: severe tier "
                         f"{severe['mean_bar0']:.1f} -> {severe['mean_bar']:.1f} ticks "
                         f"({severe['pct_change']:+.1f}%, p = {severe['p']})")

        latency = test(regime, SEVERE, "mean_latency_ticks")
        if latency is not None:
            ok = latency["mean_bar"] < latency["mean_bar0"] and (latency["p"] or 1) < 0.05
            lines.append(f"- **{regime} H3** {'PASS' if ok else 'FAIL'}: mean latency "
                         f"{latency['mean_bar0']:.1f} -> {latency['mean_bar']:.1f} ticks "
                         f"({latency['pct_change']:+.1f}%, p = {latency['p']})")

        block = agg[agg["regime"] == regime].sort_values("eligible_share_mean")
        keeping = block[block["gain_kept"] >= KEEP]
        if not keeping.empty:
            first = keeping.iloc[0]
            lines.append(f"- **{regime} readout**: {first['eligible_share_mean']:.0%} of "
                         f"anomalies eligible (bar {first['bar']:g}) keeps "
                         f"{first['gain_kept']:.0%} of full preemption's gain")
    return lines


def markdown_table(agg: pd.DataFrame) -> str:
    cols = [
        ("eligible_share", "Eligible", "{:.0%}"),
        ("preemptions", "Preemptions", "{:.1f}"),
        ("weighted_anomaly_response_ticks", "Weighted resp.", "{:.1f}"),
        ("severe_response_ticks", f"Severe (≥{SEVERE})", "{:.1f}"),
        ("mild_response_ticks", f"Mild (<{MILD})", "{:.1f}"),
        ("mean_latency_ticks", "Latency", "{:.1f}"),
        ("completion_rate", "Completion", "{:.3f}"),
        ("mean_risk_exposure", "Risk", "{:.4f}"),
    ]
    out: list[str] = []
    for regime in sorted(agg["regime"].unique()):
        block = agg[agg["regime"] == regime].sort_values("bar")
        out.append(f"### {regime}\n")
        out.append("| Bar | " + " | ".join(c[1] for c in cols) + " | Gain kept |")
        out.append("|---|" + "---|" * (len(cols) + 1))
        for _, row in block.iterrows():
            cells = []
            for metric, _, fmt in cols:
                mean, ci = row[f"{metric}_mean"], row[f"{metric}_ci"]
                text = fmt.format(mean)
                if metric != "eligible_share":  # measured, near-constant: no CI
                    text += " ± " + fmt.format(ci)
                cells.append(text)
            bar = "never" if row["bar"] >= NEVER else f"{row['bar']:g}"
            kept = "" if pd.isna(row["gain_kept"]) else f"{row['gain_kept']:.0%}"
            out.append(f"| {bar} | " + " | ".join(cells) + f" | {kept} |")
        out.append(f"\nn = {int(block['n'].min())}–{int(block['n'].max())} seeds per bar; "
                   "± is the 95% CI half-width.\n")
    return "\n".join(out)


def figure(agg: pd.DataFrame, out_dir: Path) -> None:
    _style()
    regimes = sorted(agg["regime"].unique())
    fig, axes = plt.subplots(len(regimes), 3, figsize=(10, 3.0 * len(regimes)), squeeze=False)
    for i, regime in enumerate(regimes):
        block = agg[agg["regime"] == regime].sort_values("eligible_share_mean")
        x = block["eligible_share_mean"] * 100

        ax = axes[i][0]
        # Not the mild tier: it is ~800 ticks of mostly censored, never-tasked
        # anomalies (Finding 27), flat in the bar, and it flattens these curves.
        for metric, label in (("weighted_anomaly_response_ticks", "weighted, all"),
                              ("severe_response_ticks", f"severe (≥{SEVERE})")):
            ax.errorbar(x, block[f"{metric}_mean"], yerr=block[f"{metric}_ci"],
                        marker="o", ms=3, capsize=2, label=label)
        ax.set_ylabel("anomaly response (ticks)")
        ax.legend(fontsize=7)

        ax = axes[i][1]
        ax.errorbar(x, block["preemptions_mean"], yerr=block["preemptions_ci"],
                    marker="o", ms=3, capsize=2, color="C3")
        ax.set_ylabel("preemptions per run")

        ax = axes[i][2]
        ax.errorbar(x, block["mean_latency_ticks_mean"], yerr=block["mean_latency_ticks_ci"],
                    marker="o", ms=3, capsize=2, color="C4")
        ax.set_ylabel("mean task latency (ticks)")

        for ax in axes[i]:
            ax.set_xlim(-5, 105)
            ax.set_title(regime, fontsize=9)
        for ax in axes[i]:
            ax.set_xlabel("anomalies eligible for preemption (%)")
    fig.tight_layout()
    _save(fig, out_dir, "dose_response")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, required=True)
    parser.add_argument("--out", type=Path, help="default: <runs>/analysis")
    args = parser.parse_args()
    out_dir = args.out or args.runs / "analysis"
    out_dir.mkdir(parents=True, exist_ok=True)

    df = load(args.runs)
    agg = aggregate(df)
    tests = paired(df)
    df.to_csv(out_dir / "dose_runs.csv", index=False)
    agg.to_csv(out_dir / "dose_summary.csv", index=False)
    tests.to_csv(out_dir / "dose_tests.csv", index=False)

    report = ("# Preemption dose-response\n\n" + markdown_table(agg)
              + "\n## Pre-registered hypotheses\n\n" + "\n".join(hypotheses(agg, tests)) + "\n")
    (out_dir / "dose.md").write_text(report, encoding="utf-8")
    figure(agg, out_dir)
    _print(report)


if __name__ == "__main__":
    main()
