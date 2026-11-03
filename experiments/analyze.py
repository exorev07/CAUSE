"""Turn a directory of runs into the paper's tables and figures.

Reads `summary.json` from every run in a campaign, aggregates across seeds, and
emits:

    results.csv         one row per run -- the raw material, nothing dropped
    aggregate.csv       mean +/- 95% CI per (scenario, policy) condition
    results.md          the comparison table, ready to paste into notes
    results.tex         the same table as LaTeX, for the IEEE/Springer draft
    fig_*.png/pdf       figures, regenerated from data every time

**Every figure is generated here, never drawn by hand.** That is what makes the
paper reproducible: re-run the campaign, re-run this, and the numbers and plots
update together. A hand-edited figure is a number with no `run_id`, which is the
one thing docs/roadmap.md forbids.

Statistics: differences between policies are reported with a 95% confidence
interval on the mean across seeds, and policy-vs-baseline comparisons use
Welch's t-test (unequal variances, since nothing guarantees two policies have
the same spread). With the default 5 seeds these intervals are wide -- that is
honest, and the fix is more seeds, not a narrower-looking statistic.

Usage:
    python experiments/analyze.py --runs data/runs/baselines
    python experiments/analyze.py --runs data/runs/baselines --baseline nearest
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import matplotlib
import pandas as pd

matplotlib.use("Agg")  # no display on a headless box; must precede pyplot
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from cause.config import SimConfig  # noqa: E402
from cause.sim import Simulation  # noqa: E402

# Metrics reported in the comparison table, with display names and direction.
# `higher_is_better` drives both the arrow in the table and which tail of the
# t-test is the interesting one.
METRICS: dict[str, dict[str, Any]] = {
    "completion_rate": {"label": "Completion rate", "higher_is_better": True, "fmt": "{:.3f}"},
    "mean_latency_ticks": {"label": "Mean latency (ticks)", "higher_is_better": False,
                           "fmt": "{:.1f}"},
    "p95_latency_ticks": {"label": "P95 latency (ticks)", "higher_is_better": False,
                          "fmt": "{:.1f}"},
    "mean_wait_ticks": {"label": "Mean wait (ticks)", "higher_is_better": False, "fmt": "{:.2f}"},
    "total_energy": {"label": "Total energy", "higher_is_better": False, "fmt": "{:.1f}"},
    "load_gini": {"label": "Load Gini", "higher_is_better": False, "fmt": "{:.3f}"},
    "mean_risk_exposure": {"label": "Risk exposure", "higher_is_better": False,
                           "fmt": "{:.4f}"},
    "preemptions": {"label": "Preemptions", "higher_is_better": False, "fmt": "{:.1f}"},
    # Churn from any commitment mode (ADR 0019 §D). Hidden when all zero: a
    # firm-only campaign has none.
    "reallocations_per_task": {"label": "Reallocations / task", "higher_is_better": False,
                               "fmt": "{:.3f}", "zero_hidden": True},
    "wasted_distance_share": {"label": "Distance to dropped tasks (share)",
                              "higher_is_better": False, "fmt": "{:.4f}", "zero_hidden": True},
    "final_mean_uncertainty": {"label": "Final uncertainty", "higher_is_better": False,
                               "fmt": "{:.3f}"},
    "final_mean_uncertainty_taskable": {"label": "Final uncertainty, taskable assets",
                                        "higher_is_better": False, "fmt": "{:.3f}"},
    "drones_grounded": {"label": "Drones grounded", "higher_is_better": False, "fmt": "{:.2f}"},
    "mean_anomaly_response_ticks": {"label": "Anomaly response (ticks)",
                                    "higher_is_better": False, "fmt": "{:.1f}"},
    "weighted_anomaly_response_ticks": {"label": "Anomaly response, crit.-weighted",
                                        "higher_is_better": False, "fmt": "{:.1f}"},
    # Comms (ADR 0013). `zero_hidden`: all zero means comms were off, and a row
    # of zeros in every other campaign's table would only be noise.
    "comms_out_of_contact_share": {"label": "Out of ground contact", "higher_is_better": False,
                                   "fmt": "{:.3f}", "zero_hidden": True},
    "comms_tx_per_drone_tick": {"label": "Transmissions / drone / tick",
                                "higher_is_better": False, "fmt": "{:.1f}",
                                "zero_hidden": True},
    "conflicting_awards": {"label": "Conflicting awards", "higher_is_better": False,
                           "fmt": "{:.1f}", "zero_hidden": True},
    "duplicate_inspections": {"label": "Duplicate inspections", "higher_is_better": False,
                              "fmt": "{:.1f}", "zero_hidden": True},
    "wasted_flight_distance": {"label": "Wasted flight (cells)", "higher_is_better": False,
                               "fmt": "{:.0f}", "zero_hidden": True},
    "mean_report_delay_ticks": {"label": "Report delay (ticks)", "higher_is_better": False,
                                "fmt": "{:.1f}", "zero_hidden": True},
}


def present_metrics(df: pd.DataFrame) -> list[str]:
    """Metrics this campaign recorded, minus the comms ones it never used."""
    return [
        m for m, meta in METRICS.items()
        if m in df.columns
        and not (meta.get("zero_hidden") and not df[m].fillna(0).ne(0).any())
    ]

# Order conditions weakest-first so tables read as a progression.
POLICY_ORDER = [
    "arbitrary",
    "nearest",
    "fixed",
    "urgency",
    # Commitment policies on urgency bidding (ADR 0011).
    "urgency+preempt",
    "urgency+preempt_reserve",
    "urgency+energy_switch",
    "urgency+learned",  # PPO commitment policy (ADR 0015)
]

PALETTE = {
    "arbitrary": "#94a3b8",
    "nearest": "#38bdf8",
    "fixed": "#22c55e",
    "urgency": "#0d9488",
    "urgency+preempt": "#6366f1",
    "urgency+preempt_reserve": "#a855f7",
    "urgency+energy_switch": "#ec4899",
    "urgency+learned": "#f59e0b",
}


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #


def config_from_json(raw: dict[str, Any]) -> SimConfig:
    """Rebuild the SimConfig a run recorded in its `config.json`.

    Fields a newer SimConfig added take their defaults (older runs predate
    them); fields it dropped are ignored. JSON lists go back to tuples.
    """
    def build(cls: type, data: dict[str, Any]) -> Any:
        kwargs: dict[str, Any] = {}
        for f in dataclasses.fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            default = getattr(cls(), f.name) if f.name != "seed" else None
            if dataclasses.is_dataclass(default) and isinstance(value, dict):
                value = build(type(default), value)
            elif isinstance(value, list):
                value = tuple(value)
            kwargs[f.name] = value
        return cls(**kwargs)

    return build(SimConfig, raw)


@lru_cache(maxsize=256)
def _untaskable(config_text: str) -> tuple[int, dict[str, tuple[float, float]]]:
    """Asset count, and {id: (initial uncertainty, decay rate)} for every asset
    that can never generate a task on its own.

    info_value = criticality x uncertainty and uncertainty is capped at 1.0, so
    an asset with criticality below `generation_threshold` never crosses it and
    is inspected only on a manager flag (Finding 27). The world is rebuilt from
    the run's own config, so the set is exact, not inferred from the seed.
    """
    config = config_from_json(json.loads(config_text))
    sim = Simulation(config)
    threshold = config.tasks.generation_threshold
    low = {
        a.id: (a.uncertainty, a.uncertainty_rate * config.dt)
        for a in sim.state.assets.values()
        if a.criticality < threshold
    }
    return len(sim.state.assets), low


def taskable_uncertainty(run_dir: Path, final_mean: float, ticks: int) -> float:
    """Final mean uncertainty over the assets the system can task on its own.

    Untaskable assets are taken out of the logged fleet-wide mean, which needs
    each one's final value. Uncertainty only grows linearly, rises on injection
    and resets to 0 on inspection, so pure growth since the last inspection is a
    lower bound; when that bound reaches 1.0 the asset is exactly 1.0. If any
    untaskable asset might still be below 1.0 at the end (a short run, a recent
    manager flag), the run returns NaN rather than a wrong number.
    """
    config_path = run_dir / "config.json"
    if not config_path.is_file() or pd.isna(final_mean):
        return float("nan")
    n, low = _untaskable(config_path.read_text(encoding="utf-8"))
    if not low:
        return float(final_mean)

    last: dict[str, float] = {}
    tasks_csv = run_dir / "tasks.csv"
    if tasks_csv.is_file():
        tasks = pd.read_csv(tasks_csv, usecols=["asset_id", "completed_tick"])
        done = tasks[tasks["asset_id"].isin(low)].dropna(subset=["completed_tick"])
        last = done.groupby("asset_id")["completed_tick"].max().to_dict()

    for asset_id, (initial, rate) in low.items():
        floor = (
            rate * (ticks - last[asset_id]) if asset_id in last else initial + rate * ticks
        )
        if floor < 1.0:
            return float("nan")
    return (n * final_mean - len(low)) / (n - len(low))


def load_runs(runs_dir: Path) -> pd.DataFrame:
    """Collect every run's summary into one frame, one row per run."""
    rows: list[dict[str, Any]] = []
    for summary_path in sorted(runs_dir.glob("*/summary.json")):
        data = json.loads(summary_path.read_text(encoding="utf-8"))
        data.setdefault("scenario", "nominal")  # runs from the bare CLI predate scenarios
        data["run_dir"] = summary_path.parent.name
        data["final_mean_uncertainty_taskable"] = taskable_uncertainty(
            summary_path.parent, data.get("final_mean_uncertainty", float("nan")),
            data.get("ticks", 0),
        )
        rows.append(data)

    if not rows:
        raise SystemExit(
            f"no runs found under {runs_dir}\n"
            "expected <runs_dir>/<run_id>/summary.json -- run run_experiment.py first"
        )

    df = pd.DataFrame(rows)
    df["policy"] = pd.Categorical(
        df["policy"],
        categories=[p for p in POLICY_ORDER if p in set(df["policy"])] +
                   sorted(set(df["policy"]) - set(POLICY_ORDER)),
        ordered=True,
    )
    return df.sort_values(["scenario", "policy", "seed"]).reset_index(drop=True)


def ci95(series: pd.Series) -> float:
    """Half-width of the 95% CI on the mean. 0.0 for a single sample.

    Uses the t-distribution rather than 1.96*sem: with 5 seeds the normal
    approximation understates the interval by roughly 30%, which would make
    differences look more certain than they are.
    """
    clean = series.dropna()
    n = len(clean)
    if n < 2:
        return 0.0
    from scipy import stats

    return float(stats.t.ppf(0.975, n - 1) * clean.std(ddof=1) / (n**0.5))


def aggregate(df: pd.DataFrame) -> pd.DataFrame:
    """Mean, std, CI and n per (scenario, policy) for every metric."""
    present = present_metrics(df)
    grouped = df.groupby(["scenario", "policy"], observed=True)

    out = grouped.agg(n=("seed", "count")).reset_index()
    for metric in present:
        stats_df = grouped[metric].agg(["mean", "std"]).reset_index()
        ci_df = grouped[metric].apply(ci95).reset_index(name=f"{metric}_ci")
        out = out.merge(stats_df.rename(
            columns={"mean": f"{metric}_mean", "std": f"{metric}_std"}
        ), on=["scenario", "policy"])
        out = out.merge(ci_df, on=["scenario", "policy"])
    return out


# --------------------------------------------------------------------------- #
# Significance
# --------------------------------------------------------------------------- #


def compare(df: pd.DataFrame, baseline: str) -> pd.DataFrame:
    """Welch's t-test of every policy against the baseline, per scenario.

    Welch rather than Student because two policies have no reason to share a
    variance -- a weak policy is usually also a more erratic one, and assuming
    equal variances would inflate significance exactly where it is least
    deserved.
    """
    from scipy import stats

    rows: list[dict[str, Any]] = []
    present = set(present_metrics(df))
    for scenario, block in df.groupby("scenario", observed=True):
        base = block[block["policy"] == baseline]
        if base.empty:
            continue
        for policy, group in block.groupby("policy", observed=True):
            if policy == baseline:
                continue
            for metric, meta in METRICS.items():
                if metric not in present:
                    continue
                a, b = group[metric].dropna(), base[metric].dropna()
                if len(a) < 2 or len(b) < 2:
                    continue
                t_stat, p_value = stats.ttest_ind(a, b, equal_var=False)
                delta = a.mean() - b.mean()
                improved = (delta > 0) == meta["higher_is_better"]
                rows.append({
                    "scenario": scenario,
                    "policy": policy,
                    "baseline": baseline,
                    "metric": metric,
                    "delta": round(float(delta), 6),
                    "pct_change": (round(float(delta / b.mean() * 100), 2)
                                   if b.mean() else None),
                    "t": round(float(t_stat), 3),
                    "p": round(float(p_value), 5),
                    "significant_05": bool(p_value < 0.05),
                    "improved": bool(improved),
                })
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- #
# Tables
# --------------------------------------------------------------------------- #


def _cell(agg_row: pd.Series, metric: str) -> str:
    mean, ci = agg_row.get(f"{metric}_mean"), agg_row.get(f"{metric}_ci", 0.0)
    if pd.isna(mean):
        return "--"
    fmt = METRICS[metric]["fmt"]
    return f"{fmt.format(mean)} ± {fmt.format(ci)}" if ci else fmt.format(mean)


def markdown_table(agg: pd.DataFrame, df: pd.DataFrame) -> str:
    """Metrics as rows, policies as columns -- one table per scenario."""
    present = [m for m in METRICS if f"{m}_mean" in agg.columns]
    lines = [
        "# CAUSE — baseline comparison",
        "",
        f"{len(df)} runs · {df['seed'].nunique()} seeds · {df['ticks'].iloc[0]} ticks per run",
        "",
        "Values are mean ± 95% CI across seeds. Arrows mark the better direction.",
        "",
    ]
    for scenario, block in agg.groupby("scenario", observed=True):
        policies = list(block["policy"])
        lines += [f"## {scenario}", "",
                  "| Metric | " + " | ".join(policies) + " |",
                  "|---|" + "---|" * len(policies)]
        for metric in present:
            arrow = "↑" if METRICS[metric]["higher_is_better"] else "↓"
            cells = [_cell(block[block["policy"] == p].iloc[0], metric) for p in policies]
            lines.append(f"| {METRICS[metric]['label']} {arrow} | " + " | ".join(cells) + " |")
        lines.append("")
    return "\n".join(lines)


def latex_table(agg: pd.DataFrame) -> str:
    """The same table for the paper. IEEE-ish; adjust the float spec to taste."""
    present = [m for m in METRICS if f"{m}_mean" in agg.columns]
    out: list[str] = []
    for scenario, block in agg.groupby("scenario", observed=True):
        policies = list(block["policy"])
        out += [
            "\\begin{table}[t]",
            "\\centering",
            f"\\caption{{Baseline comparison, {scenario} scenario "
            "(mean $\\pm$ 95\\% CI across seeds).}}",
            f"\\label{{tab:baselines-{scenario}}}",
            "\\begin{tabular}{l" + "c" * len(policies) + "}",
            "\\toprule",
            "Metric & " + " & ".join(policies) + " \\\\",
            "\\midrule",
        ]
        for metric in present:
            arrow = "$\\uparrow$" if METRICS[metric]["higher_is_better"] else "$\\downarrow$"
            cells = [
                _cell(block[block["policy"] == p].iloc[0], metric).replace("±", "$\\pm$")
                for p in policies
            ]
            out.append(f"{METRICS[metric]['label']} {arrow} & " + " & ".join(cells) + " \\\\")
        out += ["\\bottomrule", "\\end{tabular}", "\\end{table}", ""]
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Figures
# --------------------------------------------------------------------------- #


def _style() -> None:
    plt.rcParams.update({
        "figure.dpi": 150,
        "font.size": 9,
        "axes.grid": True,
        "grid.alpha": 0.25,
        "axes.spines.top": False,
        "axes.spines.right": False,
    })


def _save(fig: plt.Figure, out_dir: Path, name: str) -> None:
    """PNG for notes and slides, PDF for the paper -- vector, no resampling."""
    for ext in ("png", "pdf"):
        fig.savefig(out_dir / f"{name}.{ext}", bbox_inches="tight")
    plt.close(fig)


def figure_metric_bars(agg: pd.DataFrame, out_dir: Path) -> None:
    """Grouped bars per metric: policies within scenarios, with CI whiskers."""
    present = [m for m in METRICS if f"{m}_mean" in agg.columns][:6]
    scenarios = list(agg["scenario"].unique())
    policies = [p for p in POLICY_ORDER if p in set(agg["policy"])]

    fig, axes = plt.subplots(2, 3, figsize=(11, 6))
    for ax, metric in zip(axes.flat, present, strict=False):
        width = 0.8 / max(len(policies), 1)
        for i, policy in enumerate(policies):
            rows = agg[agg["policy"] == policy].set_index("scenario")
            xs = [j + i * width - 0.4 + width / 2 for j in range(len(scenarios))]
            means = [rows[f"{metric}_mean"].get(s, float("nan")) for s in scenarios]
            errs = [rows.get(f"{metric}_ci", pd.Series()).get(s, 0.0) for s in scenarios]
            ax.bar(xs, means, width=width, yerr=errs, capsize=2,
                   label=policy, color=PALETTE.get(policy, "#64748b"))
        arrow = "↑" if METRICS[metric]["higher_is_better"] else "↓"
        ax.set_title(f"{METRICS[metric]['label']} {arrow}", fontsize=9)
        ax.set_xticks(range(len(scenarios)))
        ax.set_xticklabels(scenarios, rotation=0 if len(scenarios) < 4 else 30, ha="center")
    for ax in axes.flat[len(present):]:
        ax.set_visible(False)

    handles, labels = axes.flat[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=len(policies), frameon=False)
    fig.suptitle("CAUSE — policy comparison (mean ± 95% CI)", fontsize=11)
    fig.tight_layout(rect=(0, 0.05, 1, 0.97))
    _save(fig, out_dir, "fig_metrics")


def figure_latency_distribution(df: pd.DataFrame, runs_dir: Path, out_dir: Path) -> None:
    """Per-task latency distributions, pooled across seeds.

    The summary reports a mean; this shows the shape behind it. A policy can win
    on the mean while having a long tail of neglected tasks, and that tail is the
    thing a fleet manager actually feels.
    """
    scenarios = list(df["scenario"].unique())
    fig, axes = plt.subplots(1, len(scenarios), figsize=(5 * len(scenarios), 3.4), squeeze=False)

    for ax, scenario in zip(axes.flat, scenarios, strict=False):
        block = df[df["scenario"] == scenario]
        data, labels, colors = [], [], []
        for policy in [p for p in POLICY_ORDER if p in set(block["policy"])]:
            pooled: list[float] = []
            for run_dir in block[block["policy"] == policy]["run_dir"]:
                tasks_csv = runs_dir / run_dir / "tasks.csv"
                if not tasks_csv.is_file():
                    continue
                tasks = pd.read_csv(tasks_csv)
                done = tasks[tasks["status"] == "done"]["total_latency_ticks"].dropna()
                pooled.extend(done.tolist())
            if pooled:
                data.append(pooled)
                labels.append(policy)
                colors.append(PALETTE.get(policy, "#64748b"))

        if not data:
            ax.set_visible(False)
            continue
        parts = ax.boxplot(data, tick_labels=labels, patch_artist=True, showfliers=False,
                           medianprops={"color": "#0f172a"})
        for patch, color in zip(parts["boxes"], colors, strict=False):
            patch.set_facecolor(color)
            patch.set_alpha(0.75)
        ax.set_title(scenario, fontsize=10)
        ax.set_ylabel("task latency (ticks)")

    fig.suptitle("Task latency distribution (completed tasks, pooled across seeds)", fontsize=11)
    fig.tight_layout()
    _save(fig, out_dir, "fig_latency_distribution")


def figure_uncertainty_over_time(df: pd.DataFrame, runs_dir: Path, out_dir: Path) -> None:
    """Fleet-wide mean uncertainty vs. tick -- the active-sensing story.

    This is the figure that shows the system *working*: uncertainty climbs while
    the fleet is outpaced, then settles once inspection throughput catches the
    decay rate. A policy that never reaches equilibrium is visible instantly.
    """
    scenarios = list(df["scenario"].unique())
    fig, axes = plt.subplots(1, len(scenarios), figsize=(5 * len(scenarios), 3.2), squeeze=False)

    for ax, scenario in zip(axes.flat, scenarios, strict=False):
        block = df[df["scenario"] == scenario]
        for policy in [p for p in POLICY_ORDER if p in set(block["policy"])]:
            curves = []
            for run_dir in block[block["policy"] == policy]["run_dir"]:
                ticks_csv = runs_dir / run_dir / "ticks.csv"
                if ticks_csv.is_file():
                    curves.append(pd.read_csv(ticks_csv).set_index("tick")["mean_uncertainty"])
            if not curves:
                continue
            # Mean across seeds with a +/-1 sd band, so run-to-run spread is
            # visible rather than averaged into a falsely smooth line.
            matrix = pd.concat(curves, axis=1)
            mean, sd = matrix.mean(axis=1), matrix.std(axis=1)
            color = PALETTE.get(policy, "#64748b")
            ax.plot(mean.index, mean, label=policy, color=color, linewidth=1.4)
            ax.fill_between(mean.index, mean - sd, mean + sd, color=color, alpha=0.15)
        ax.set_title(scenario, fontsize=10)
        ax.set_xlabel("tick")
        ax.set_ylabel("mean uncertainty")
        ax.legend(frameon=False, fontsize=8)

    fig.suptitle("Fleet-wide belief uncertainty over time (mean ± 1 sd across seeds)",
                 fontsize=11)
    fig.tight_layout()
    _save(fig, out_dir, "fig_uncertainty")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def _print(text: str) -> None:
    """Print to a console that may not be UTF-8.

    The written files are always UTF-8, but a Windows terminal defaults to
    cp1252 and raises on the arrows and +/- signs in the table. Degrade the
    console output rather than failing the whole analysis over it.
    """
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "ascii"
        print(text.encode(encoding, errors="replace").decode(encoding))


def main() -> None:
    parser = argparse.ArgumentParser(description="Aggregate CAUSE runs into tables and figures.")
    parser.add_argument("--runs", type=Path, required=True, help="campaign directory")
    parser.add_argument("--out", type=Path, help="where to write (default <runs>/analysis)")
    parser.add_argument("--baseline", default="nearest",
                        help="policy the others are tested against (default: nearest)")
    parser.add_argument("--no-figures", action="store_true", help="tables only")
    args = parser.parse_args()

    df = load_runs(args.runs)
    out_dir = args.out or (args.runs / "analysis")
    out_dir.mkdir(parents=True, exist_ok=True)
    _style()

    agg = aggregate(df)
    df.to_csv(out_dir / "results.csv", index=False)
    agg.to_csv(out_dir / "aggregate.csv", index=False)
    (out_dir / "results.md").write_text(markdown_table(agg, df), encoding="utf-8")
    (out_dir / "results.tex").write_text(latex_table(agg), encoding="utf-8")

    tests = compare(df, args.baseline)
    if not tests.empty:
        tests.to_csv(out_dir / "significance.csv", index=False)

    if not args.no_figures:
        figure_metric_bars(agg, out_dir)
        figure_latency_distribution(df, args.runs, out_dir)
        figure_uncertainty_over_time(df, args.runs, out_dir)

    _print(markdown_table(agg, df))
    if not tests.empty:
        wins = tests[tests["significant_05"] & tests["improved"]]
        print(f"\n  significant improvements over '{args.baseline}' (p < 0.05): {len(wins)}")
        for _, row in wins.iterrows():
            print(f"    {row['scenario']:<13} {row['policy']:<10} {row['metric']:<24}"
                  f" {row['pct_change']:+.1f}%  (p={row['p']})")
    print(f"\n  wrote {out_dir}\n")


if __name__ == "__main__":
    main()
