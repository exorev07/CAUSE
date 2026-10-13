"""Recovery speed after a shock: ticks until the fleet is back to baseline.

Reads a campaign run with a scenario in `run_experiment.SHOCKS` and turns each
run's `ticks.csv` into recovery numbers, then aggregates per policy.

Definitions (all on `mean_uncertainty`, the fleet-wide belief error):

- baseline  mean over the 500 ticks before the shock
- peak      maximum in the 500 ticks after the shock; `excess` is peak minus
            baseline. Windowed because a regional shock's excess is small enough
            that an ordinary fluctuation late in the run can exceed it, and the
            recovery search would then start from that fluctuation.
- recovery  first tick after the peak where a 50-tick rolling mean is back within
            10% of `excess` above baseline, counted from the shock. A run that
            never gets there is *censored* at the end of the run and reported as
            such, not dropped: dropping slow runs would flatter the slow policy.
- area      summed excess over the post-shock window (total harm, not just time)

And per shocked *asset* (`tasks.csv`), which a regional shock needs: one quadrant
barely moves the fleet-wide mean, so the threshold above sits close to its
ordinary noise. An asset counts as answered at its first completed inspection
after the shock, from whichever task. Counting only the priority tasks the shock
spawned is wrong: one that goes stale unassigned is replaced by a priority-0
task, and the asset would look never answered.

- clearance     ticks from the shock until the last shocked asset is inspected
- shock_latency mean ticks from the shock to each shocked asset's inspection

    python experiments/recovery.py --runs data/runs/shock
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_experiment import SCENARIOS, SHOCKS, apply_overrides, shock_cells  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend"))
from cause.config import SimConfig  # noqa: E402
from cause.sim import Simulation, build_policy  # noqa: E402

PRE_WINDOW = 500
PEAK_WINDOW = 500
SMOOTH = 50
TOLERANCE = 0.10


def recovery_stats(
    ticks: pd.DataFrame,
    shock_tick: int,
    tolerance: float = TOLERANCE,
    smooth_window: int = SMOOTH,
) -> dict[str, float | bool]:
    u = ticks.set_index("tick")["mean_uncertainty"]
    baseline = u.loc[shock_tick - PRE_WINDOW : shock_tick - 1].mean()
    post = u.loc[shock_tick:]
    early = post.loc[: shock_tick + PEAK_WINDOW]
    peak_tick = int(early.idxmax())
    excess = float(early.max() - baseline)
    smooth = post.rolling(smooth_window, min_periods=1).mean()
    back = smooth.loc[peak_tick:] <= baseline + tolerance * excess
    recovered = bool(back.any())
    end = int(back.idxmax()) if recovered else int(u.index[-1])
    return {
        "baseline": float(baseline),
        "peak": float(early.max()),
        "excess": excess,
        "ticks_to_peak": peak_tick - shock_tick,
        "recovery_ticks": end - shock_tick,
        "recovered": recovered,
        "area": float((post - baseline).clip(lower=0).sum()),
    }


def shocked_assets(scenario: str, seed: int) -> set[str]:
    """Asset ids inside the shock, rebuilt from the seed (layout is seeded)."""
    config = apply_overrides(SimConfig(seed=seed), SCENARIOS[scenario])
    sim = Simulation(config, policy=build_policy("nearest", config))
    cells = set(shock_cells(sim, SHOCKS[scenario]))
    return {a.id for a in sim.state.assets.values() if (a.cell[0], a.cell[1]) in cells}


def clearance_stats(
    tasks: pd.DataFrame, shock_tick: int, assets: set[str], end_tick: int
) -> dict[str, float | bool]:
    after = tasks[tasks["asset_id"].isin(assets) & (tasks["completed_tick"] >= shock_tick)]
    first = after.groupby("asset_id")["completed_tick"].min().reindex(sorted(assets))
    # An asset never inspected is censored at the end of the run, not dropped.
    answered = first.fillna(end_tick) - shock_tick
    return {
        "shock_assets": len(assets),
        "unanswered": int(first.isna().sum()),
        "clearance": float(answered.max()),
        "shock_latency": float(answered.mean()),
    }


def load(runs: Path, **kwargs: float) -> pd.DataFrame:
    rows = []
    for summary in sorted(runs.glob("*/summary.json")):
        meta = json.loads(summary.read_text(encoding="utf-8"))
        shock = SHOCKS.get(meta["scenario"])
        if shock is None:
            continue
        ticks = pd.read_csv(summary.parent / "ticks.csv")
        tasks = pd.read_csv(summary.parent / "tasks.csv")
        rows.append(
            {"scenario": meta["scenario"], "policy": meta["policy"], "seed": meta["seed"],
             **recovery_stats(ticks, shock.tick, **kwargs),
             **clearance_stats(tasks, shock.tick,
                               shocked_assets(meta["scenario"], meta["seed"]),
                               int(ticks["tick"].iloc[-1]))}
        )
    if not rows:
        raise SystemExit(f"no shock runs under {runs}")
    return pd.DataFrame(rows)


def compare(df: pd.DataFrame, baseline: str = "nearest") -> pd.DataFrame:
    """Welch's t-test against `baseline` per scenario, as analyze.py does."""
    from scipy import stats

    rows = []
    for (scenario, policy), group in df.groupby(["scenario", "policy"]):
        base = df[(df["scenario"] == scenario) & (df["policy"] == baseline)]
        if policy == baseline or base.empty:
            continue
        for metric in ("recovery_ticks", "area", "clearance", "shock_latency", "baseline"):
            _, p = stats.ttest_ind(group[metric], base[metric], equal_var=False)
            delta = group[metric].mean() - base[metric].mean()
            rows.append({"scenario": scenario, "policy": policy, "metric": metric,
                         "delta": round(float(delta), 3),
                         "pct": round(float(delta / base[metric].mean() * 100), 1),
                         "p": round(float(p), 5)})
    return pd.DataFrame(rows)


def sensitivity(runs: Path) -> pd.DataFrame:
    """Mean recovery ticks across metric definitions. A ranking that flips with
    the tolerance would be an artefact of the definition, not a finding."""
    frames = []
    for tolerance in (0.05, 0.10, 0.20):
        for smooth_window in (25, 50, 100):
            df = load(runs, tolerance=tolerance, smooth_window=smooth_window)
            agg = df.groupby(["scenario", "policy"])["recovery_ticks"].mean()
            frames.append(agg.rename(f"tol{tolerance:.2f}_w{smooth_window}"))
    return pd.concat(frames, axis=1).round(1)


def figure(runs: Path, df: pd.DataFrame, out: Path) -> None:
    # SHOCKS order (whole map, then regional), two per row.
    scenarios = [s for s in SHOCKS if s in set(df["scenario"])]
    rows = (len(scenarios) + 1) // 2
    fig, axes = plt.subplots(rows, 2, figsize=(12, 4 * rows), squeeze=False)
    for ax in axes.flat[len(scenarios):]:
        ax.set_visible(False)
    for ax, scenario in zip(axes.flat, scenarios, strict=False):
        shock_tick = SHOCKS[scenario].tick
        for policy in sorted(df["policy"].unique()):
            curves = []
            for summary in runs.glob(f"{scenario}__{policy}__s*/summary.json"):
                t = pd.read_csv(summary.parent / "ticks.csv").set_index("tick")["mean_uncertainty"]
                curves.append(t.rolling(SMOOTH, min_periods=1).mean())
            mean = pd.concat(curves, axis=1).mean(axis=1)
            ax.plot(mean.index - shock_tick, mean.values, label=policy)
        ax.axvline(0, color="grey", ls=":")
        ax.set_xlim(-PRE_WINDOW, None)
        ax.set(title=scenario, xlabel="ticks since shock", ylabel="mean uncertainty")
        ax.legend()
    fig.tight_layout()
    fig.savefig(out / "fig_recovery.png", dpi=160)
    fig.savefig(out / "fig_recovery.pdf")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--runs", type=Path, required=True)
    args = parser.parse_args()

    df = load(args.runs)
    out = args.runs / "analysis"
    out.mkdir(exist_ok=True)
    df.to_csv(out / "recovery_runs.csv", index=False)
    agg = df.groupby(["scenario", "policy"]).agg(
        n=("seed", "count"),
        baseline=("baseline", "mean"),
        excess=("excess", "mean"),
        recovery_ticks=("recovery_ticks", "mean"),
        recovery_sd=("recovery_ticks", "std"),
        censored=("recovered", lambda r: int((~r).sum())),
        area=("area", "mean"),
        shock_assets=("shock_assets", "mean"),
        unanswered=("unanswered", "sum"),
        clearance=("clearance", "mean"),
        shock_latency=("shock_latency", "mean"),
    ).round(3)
    agg.to_csv(out / "recovery.csv")
    tests = compare(df)
    tests.to_csv(out / "recovery_significance.csv", index=False)
    sens = sensitivity(args.runs)
    sens.to_csv(out / "recovery_sensitivity.csv")
    text = "\n\n".join(t.to_string() for t in (agg, tests, sens))
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    figure(args.runs, df, out)


if __name__ == "__main__":
    main()
