"""ADR 0019 readout: published commitment strategies, the factorial, the value spread.

Reads `data/runs/prior_commitment/` and `data/runs/value_spread/` and tests the
four pre-registered hypotheses (ADR 0019 §G) exactly as worded there:

- H1  opportunism and reauction do not beat preempt on weighted anomaly
      response in any regime (paired by seed vs urgency+preempt, p < 0.05).
- H2  each costs more than preempt on reallocations per task (>= 2x) and on
      routine latency or energy per task (>= +5%, p < 0.05) in >= 2 regimes.
- H3  commitment explains more composite variance than scoring in >= 3 of 4
      regimes: two-way ANOVA over {nearest, fixed, urgency} x {firm, preempt},
      seeds as blocks.
- H4  in `anomaly` at w = 0.2 the scoring gap (better of fixed and urgency vs
      nearest, all firm) is below half the commitment gap (urgency+preempt vs
      urgency) on the composite.

The composite is Finding 33's: the mean of the paired % changes in weighted
anomaly response and mean latency. Drone-state time shares come from each
run's `ticks.csv`, because a large energy-scarce effect has been an operational
defect before (CLAUDE.md, Findings 10-11 and 19).

    python experiments/prior.py            # H1-H4 on seeds 1-20
    python experiments/prior.py --confirm  # H5 on seeds 21-40 (Finding 44)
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
from scipy import stats

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from analyze import _print, _save, _style, ci95  # noqa: E402

REGIMES = ("anomaly", "anomaly_spare", "anomaly_sparse", "anomaly_scarce")
REF = "urgency+preempt"
MODES = ("urgency+opportunism", "urgency+reauction")
SCORING = ("nearest", "fixed", "urgency")
ALPHA = 0.05
STATES = ("drones_idle", "drones_moving", "drones_inspecting", "drones_charging")
METRICS = (
    "weighted_anomaly_response_ticks",
    "mean_latency_ticks",
    "energy_per_task",
    "completion_rate",
    "reallocations_per_task",
    "wasted_distance_share",
    "drones_grounded",
)


def load(runs_dir: Path) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for path in sorted(runs_dir.glob("*/summary.json")):
        s = json.loads(path.read_text(encoding="utf-8"))
        ticks = pd.read_csv(path.parent / "ticks.csv", usecols=list(STATES))
        total = ticks.sum(axis=1).replace(0, np.nan)
        done = s.get("tasks_completed") or 0
        rows.append({
            "scenario": s["scenario"],
            "policy": s["policy"],
            "seed": s["seed"],
            **{k: s.get(k) for k in METRICS if k in s},
            "energy_per_task": s["total_energy"] / done if done else np.nan,
            **{f"share_{c.removeprefix('drones_')}": float((ticks[c] / total).mean())
               for c in STATES},
        })
    if not rows:
        raise SystemExit(f"no runs under {runs_dir}")
    return pd.DataFrame(rows)


def paired(df: pd.DataFrame, scenario: str, a: str, b: str, metric: str) -> dict[str, float]:
    """% change of policy a vs b, paired by seed, with a two-sided paired t-test."""
    block = df[df["scenario"] == scenario].pivot(index="seed", columns="policy", values=metric)
    if a not in block or b not in block:
        return {"pct": np.nan, "p": np.nan, "n": 0}
    pair = block[[a, b]].dropna()
    pct = (pair[a] - pair[b]) / pair[b] * 100.0
    p = stats.ttest_rel(pair[a], pair[b]).pvalue if len(pair) > 1 else np.nan
    return {"pct": float(pct.mean()), "ci": ci95(pct), "p": float(p), "n": len(pair)}


def composite(df: pd.DataFrame, scenario: str, a: str, b: str) -> dict[str, float]:
    """Finding 33's composite, per seed, then its mean and a one-sample t-test.

    In a world without anomalies (`nominal`) it is the latency change alone.
    """
    block = df[df["scenario"] == scenario]
    if not {a, b} <= set(block["policy"]):
        return {"pct": np.nan, "ci": np.nan, "p": np.nan, "n": 0}
    per_seed = []
    for metric in ("weighted_anomaly_response_ticks", "mean_latency_ticks"):
        piv = block.pivot(index="seed", columns="policy", values=metric).astype(float)
        per_seed.append((piv[a] - piv[b]) / piv[b] * 100.0)
    comp = pd.concat(per_seed, axis=1).mean(axis=1, skipna=True).dropna()
    p = stats.ttest_1samp(comp, 0.0).pvalue if len(comp) > 1 else np.nan
    return {"pct": float(comp.mean()), "ci": ci95(comp), "p": float(p), "n": len(comp)}


def fmt(r: dict[str, float]) -> str:
    star = "*" if r["p"] < ALPHA else ""
    return f"{r['pct']:+.1f}%{star}"


# -- H1, H2 -----------------------------------------------------------------


def h1_h2(df: pd.DataFrame) -> tuple[list[str], bool, bool]:
    lines = ["## H1 / H2: published strategies vs `urgency+preempt` (paired by seed, * p < 0.05)",
             "",
             "| Regime | Policy | weighted anomaly response | mean latency | energy / task "
             "| realloc / task (mode vs preempt) | wasted distance |",
             "|---|---|---|---|---|---|---|"]
    h1_ok = True
    h2_hits = {m: 0 for m in MODES}
    for regime in REGIMES:
        ref_realloc = df[(df.scenario == regime) & (df.policy == REF)]["reallocations_per_task"]
        for mode in MODES:
            war = paired(df, regime, mode, REF, "weighted_anomaly_response_ticks")
            lat = paired(df, regime, mode, REF, "mean_latency_ticks")
            ept = paired(df, regime, mode, REF, "energy_per_task")
            mine = df[(df.scenario == regime) & (df.policy == mode)]
            r_mode, r_ref = mine["reallocations_per_task"].mean(), ref_realloc.mean()
            waste = mine["wasted_distance_share"].mean()
            if war["pct"] < 0 and war["p"] < ALPHA:
                h1_ok = False
            churn = r_mode >= 2.0 * r_ref
            cost = any(r["pct"] >= 5.0 and r["p"] < ALPHA for r in (lat, ept))
            if churn and cost:
                h2_hits[mode] += 1
            lines.append(f"| {regime} | {mode} | {fmt(war)} | {fmt(lat)} | {fmt(ept)} "
                         f"| {r_mode:.3f} vs {r_ref:.3f} | {waste:.3f} |")
    h2_ok = all(n >= 2 for n in h2_hits.values())
    lines += ["",
              f"**H1 {'passes' if h1_ok else 'FAILS'}**: "
              + ("no weaker-commitment strategy beats preempt on weighted anomaly response "
                 "in any regime." if h1_ok else
                 "a weaker-commitment strategy beats preempt on weighted anomaly response "
                 "in at least one regime."),
              f"**H2 {'passes' if h2_ok else 'FAILS'}**: regimes where the mode costs >= 2x "
              "churn and >= +5% latency or energy per task: "
              + ", ".join(f"{m.split('+')[1]} {n}/4" for m, n in h2_hits.items()) + ".", ""]
    return lines, h1_ok, h2_ok


# -- H3 ---------------------------------------------------------------------


def anova_shares(block: pd.DataFrame) -> dict[str, float]:
    """Two-way ANOVA sums of squares on the composite, seeds as blocks.

    The composite per run is the mean of its weighted anomaly response and mean
    latency, each divided by that seed's mean over the six cells, so the two
    metrics weigh equally and the seed's own level is removed. Balanced design:
    the sums of squares follow directly from cell and margin means.
    """
    rows = []
    for _, r in block.iterrows():
        bid, _, commit = r["policy"].partition("+")
        rows.append({"seed": r["seed"], "scoring": bid, "commit": commit or "firm",
                     "war": r["weighted_anomaly_response_ticks"],
                     "lat": r["mean_latency_ticks"]})
    d = pd.DataFrame(rows, columns=["seed", "scoring", "commit", "war", "lat"]).dropna()
    if d["scoring"].nunique() < 2 or d["commit"].nunique() < 2:
        return dict.fromkeys(("scoring", "commitment", "interaction", "residual"), np.nan)
    for m in ("war", "lat"):
        d[m] = d[m] / d.groupby("seed")[m].transform("mean")
    d["y"] = (d["war"] + d["lat"]) / 2.0
    grand = d["y"].mean()
    ss_total = float(((d["y"] - grand) ** 2).sum())
    n_seed = d["seed"].nunique()
    n_s, n_c = d["scoring"].nunique(), d["commit"].nunique()
    ss_s = float(n_c * n_seed * ((d.groupby("scoring")["y"].mean() - grand) ** 2).sum())
    ss_c = float(n_s * n_seed * ((d.groupby("commit")["y"].mean() - grand) ** 2).sum())
    cell = d.groupby(["scoring", "commit"])["y"].mean()
    ss_cells = float(n_seed * ((cell - grand) ** 2).sum())
    ss_block = float(n_s * n_c * ((d.groupby("seed")["y"].mean() - grand) ** 2).sum())
    within = ss_total - ss_block
    return {
        "scoring": ss_s / within,
        "commitment": ss_c / within,
        "interaction": (ss_cells - ss_s - ss_c) / within,
        "residual": (within - ss_cells) / within,
    }


def h3(df: pd.DataFrame) -> tuple[list[str], bool, dict[str, dict[str, float]]]:
    cells = [s for s in SCORING] + [f"{s}+preempt" for s in SCORING]
    lines = ["## H3: share of composite variance (seeds removed)", "",
             "| Regime | commitment | scoring | interaction | residual |", "|---|---|---|---|---|"]
    wins, shares = 0, {}
    for regime in REGIMES:
        block = df[(df.scenario == regime) & (df.policy.isin(cells))]
        sh = anova_shares(block)
        shares[regime] = sh
        wins += sh["commitment"] > sh["scoring"]
        lines.append(f"| {regime} | {sh['commitment']:.1%} | {sh['scoring']:.1%} "
                     f"| {sh['interaction']:.1%} | {sh['residual']:.1%} |")
    ok = wins >= 3
    lines += ["", f"**H3 {'passes' if ok else 'FAILS'}**: commitment > scoring in {wins}/4 "
              "regimes.", ""]
    return lines, ok, shares


# -- H4 ---------------------------------------------------------------------


def h4(spread: pd.DataFrame) -> tuple[list[str], bool]:
    lines = ["## H4: value spread (composite % change, * p < 0.05)", "",
             "| Scenario | tasks created vs w=0 | fixed vs nearest | urgency vs nearest "
             "| preempt vs urgency |", "|---|---|---|---|---|"]
    ok, verdict = False, "anomaly_w20 not in this campaign"
    for world in ("nominal", "anomaly"):
        base = spread[(spread.scenario == world)]["tasks_created"].mean() \
            if "tasks_created" in spread else np.nan
        for w in ("", "_w10", "_w20", "_w30"):
            sc = world + w
            if sc not in set(spread.scenario):
                continue
            created = spread[spread.scenario == sc]["tasks_created"].mean() \
                if "tasks_created" in spread else np.nan
            fx = composite(spread, sc, "fixed", "nearest")
            ur = composite(spread, sc, "urgency", "nearest")
            cm = composite(spread, sc, "urgency+preempt", "urgency")
            lines.append(f"| {sc} | {(created / base - 1) * 100:+.1f}% | {fmt(fx)} | {fmt(ur)} "
                         f"| {fmt(cm)} |")
            if sc == "anomaly_w20":
                g_s = max(0.0, -min(fx["pct"], ur["pct"]))
                g_c = max(0.0, -cm["pct"])
                ok = g_s < 0.5 * g_c
                verdict = (f"scoring gap {g_s:.1f} points vs commitment gap {g_c:.1f} points")
    lines += ["", f"**H4 {'passes' if ok else 'FAILS'}** (anomaly, w = 0.2): {verdict}.", ""]
    return lines, ok


# -- the rest ---------------------------------------------------------------


def means_table(df: pd.DataFrame) -> list[str]:
    cols = ("weighted_anomaly_response_ticks", "mean_latency_ticks", "energy_per_task",
            "completion_rate", "reallocations_per_task", "drones_grounded",
            "share_idle", "share_moving", "share_inspecting", "share_charging")
    head = ["anomaly resp.", "latency", "energy/task", "completion", "realloc/task",
            "grounded", "idle", "moving", "inspecting", "charging"]
    lines = ["## Means over seeds (state columns: share of drone-ticks)", "",
             "| Regime | Policy | " + " | ".join(head) + " |",
             "|---|---|" + "---|" * len(head)]
    for regime in REGIMES:
        for policy, block in df[df.scenario == regime].groupby("policy", sort=False):
            vals = [block[c].mean() for c in cols]
            lines.append(f"| {regime} | {policy} | " + " | ".join(
                f"{v:.3f}" if abs(v) < 10 else f"{v:.1f}" for v in vals) + " |")
    return lines + [""]


def figure_shares(shares: dict[str, dict[str, float]], out: Path) -> None:
    _style()
    fig, ax = plt.subplots(figsize=(5.0, 2.6))
    regimes = list(shares)
    bottom = np.zeros(len(regimes))
    for part, colour in (("commitment", "#2b6cb0"), ("scoring", "#dd6b20"),
                         ("interaction", "#718096"), ("residual", "#e2e8f0")):
        vals = np.array([shares[r][part] for r in regimes])
        ax.bar(regimes, vals, bottom=bottom, label=part, color=colour)
        bottom += vals
    ax.set_ylabel("share of composite variance")
    ax.set_ylim(0, 1)
    ax.legend(fontsize=7, ncol=4, loc="upper center", bbox_to_anchor=(0.5, 1.18))
    _save(fig, out, "prior_decomposition")


def confirm(df: pd.DataFrame) -> tuple[list[str], bool]:
    """H5 (Finding 44, pre-registered before seeds 21-40 ran), on those seeds only."""
    combo, rea = "urgency+preempt_reauction", "urgency+reauction"
    lines = ["## H5 confirmation: `urgency+preempt_reauction`, seeds 21-40 "
             "(composite, * p < 0.05)", "",
             "| Regime | n | vs preempt | vs reauction | vs firm urgency |",
             "|---|---|---|---|---|"]
    a_ok = b_ok = True
    for regime in REGIMES:
        vp = composite(df, regime, combo, REF)
        vr = composite(df, regime, combo, rea)
        vf = composite(df, regime, combo, "urgency")
        a_ok &= vp["pct"] < 0 and vp["p"] < ALPHA
        if regime in ("anomaly", "anomaly_sparse"):
            b_ok &= vr["pct"] < 0 and vr["p"] < ALPHA
        else:
            b_ok &= vr["pct"] <= 2.0
        lines.append(f"| {regime} | {vp['n']} | {fmt(vp)} | {fmt(vr)} | {fmt(vf)} |")
    grounded = float(df["drones_grounded"].fillna(0).sum())
    c_ok = grounded == 0
    lines += ["",
              f"**H5a {'passes' if a_ok else 'FAILS'}** (beats preempt in all four regimes).",
              f"**H5b {'passes' if b_ok else 'FAILS'}** (beats reauction under load, within 2% "
              "with slack).",
              f"**H5c {'passes' if c_ok else 'FAILS'}** ({grounded:.0f} drones grounded).", ""]
    return lines, a_ok and b_ok and c_ok


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs", type=Path, default=Path("data/runs/prior_commitment"))
    parser.add_argument("--spread", type=Path, default=Path("data/runs/value_spread"))
    parser.add_argument("--confirm", action="store_true", help="H5 on seeds 21-40 only")
    args = parser.parse_args()

    df = load(args.runs)
    if args.confirm:
        lines, _ = confirm(df[df.seed > 20])
        text = "\n".join(["# Finding 44 confirmation", ""] + lines)
        (args.runs / "confirm_report.md").write_text(text, encoding="utf-8")
        _print(text)
        return
    # The pre-registered campaign is seeds 1-20; later seeds exist only for H5's
    # policies and would unbalance the factorial.
    df = df[df.seed <= 20]
    lines = ["# ADR 0019 readout", ""]
    l12, ok1, ok2 = h1_h2(df)
    l3, ok3, shares = h3(df)
    lines += l12 + l3
    if args.spread.is_dir():
        spread = load(args.spread)
        for path in sorted(args.spread.glob("*/summary.json")):
            s = json.loads(path.read_text(encoding="utf-8"))
            mask = (spread.scenario == s["scenario"]) & (spread.policy == s["policy"]) \
                & (spread.seed == s["seed"])
            spread.loc[mask, "tasks_created"] = s["tasks_created"]
        l4, ok4 = h4(spread)
        lines += l4
    lines += means_table(df)
    text = "\n".join(lines)
    (args.runs / "prior_report.md").write_text(text, encoding="utf-8")
    figure_shares(shares, args.runs)
    _print(text)


if __name__ == "__main__":
    main()
