"""2.5D altitude: score the pre-registered hypotheses of ADR 0016 §9.

Reads a campaign built from `configs/altitude.yaml`. Every arm is paired with
its reservations-only twin by (policy, seed); tests are one-sided Wilcoxon
signed-rank on the paired runs. ASCII output only.

    python experiments/altitude.py --runs data/runs/altitude
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from statistics import mean

from scipy.stats import wilcoxon

parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
parser.add_argument("--runs", type=Path, required=True)
RUNS = parser.parse_args().runs

# A = 85% (Finding 37, the lower of the two policies); H1b's bar is 0.6 x A.
H1B_BAR = 0.6 * 0.85
LATENCY_BAR = 0.08

rows: dict[tuple[str, str], dict[int, dict]] = defaultdict(dict)
for f in RUNS.glob("*/summary.json"):
    s = json.loads(f.read_text(encoding="utf-8"))
    rows[(s["scenario"], s["policy"])][s["seed"]] = s
policies = sorted({p for _, p in rows})


def paired(base: str, arm: str, policy: str, key: str) -> tuple[list[float], list[float]]:
    off, on = rows[(base, policy)], rows[(arm, policy)]
    seeds = sorted(set(off) & set(on))
    return [float(off[s][key] or 0) for s in seeds], [float(on[s][key] or 0) for s in seeds]


def cut(off: list[float], on: list[float]) -> float:
    return 1 - sum(on) / sum(off) if sum(off) else float("nan")


def p_value(off: list[float], on: list[float]) -> float:
    if all(a == b for a, b in zip(off, on, strict=True)):
        return 1.0
    return float(wilcoxon(off, on, alternative="greater").pvalue)


def verdict(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


def events(base: str, arm: str, policy: str) -> tuple[float, float, list[float], list[float]]:
    off, on = paired(base, arm, policy, "separation_events")
    return cut(off, on), p_value(off, on), off, on


def cost_line(base: str, arm: str, policy: str, label: str) -> tuple[str, bool]:
    c_off, c_on = paired(base, arm, policy, "completion_rate")
    l_off, l_on = paired(base, arm, policy, "mean_latency_ticks")
    g_off, g_on = paired(base, arm, policy, "drones_grounded")
    e_off, e_on = paired(base, arm, policy, "total_energy")
    dc = 100 * (mean(c_on) - mean(c_off))
    dl = mean(l_on) / mean(l_off) - 1
    de = mean(e_on) / mean(e_off) - 1
    ok = abs(dc) <= 1.0 and dl <= LATENCY_BAR and sum(g_on) <= sum(g_off)
    return (
        f"{label}: completion {dc:+.2f} pts, latency {dl:+.1%}, energy {de:+.1%}, "
        f"grounded {sum(g_off):.0f} -> {sum(g_on):.0f}",
        ok,
    )


out: list[str] = []
for policy in policies:
    out.append(f"=== {policy} ===")
    n = len(rows[("anomaly_res", policy)])

    vert = [float(s["separation_vertical"]) for s in rows[("anomaly_alt", policy)].values()]
    out.append(
        "H1a level drones on different layers never in a 1-cell event: holds by "
        "construction (1.5-cell spacing, tested in test_altitude.py); events with the "
        f"pair at different heights (mid-climb): {sum(vert):.0f} over {n} seeds"
    )

    h1b, p, off, on = events("anomaly_res", "anomaly_alt", policy)
    out.append(
        f"H1b separation-event cut, anomaly: {h1b:.1%} "
        f"(mean {mean(off):.1f} -> {mean(on):.1f}/run), p = {p:.4f}  "
        f"[>= {H1B_BAR:.0%}, p < 0.05] {verdict(h1b >= H1B_BAR and p < 0.05)}"
    )
    for level in ("tight", "loose"):
        a, b = paired("anomaly_res", "anomaly_alt", policy, f"separation_events_{level}")
        out.append(f"    sensitivity {level}: {cut(a, b):.1%} ({sum(a):.0f} -> {sum(b):.0f})")
    for where in ("asset", "en_route", "base_zone"):
        a, b = paired("anomaly_res", "anomaly_alt", policy, f"separation_{where}")
        out.append(f"    where {where}: {sum(a):.0f} -> {sum(b):.0f}")

    for base, arm in (
        ("nominal_res", "nominal_alt"),
        ("anomaly_res", "anomaly_alt"),
        ("energy_scarce_res", "energy_scarce_alt"),
    ):
        line, ok = cost_line(base, arm, policy, f"H2 cost, {base.removesuffix('_res')}")
        out.append(f"{line}  [|d| <= 1 pt, <= +{LATENCY_BAR:.0%}, not up] {verdict(ok)}")

    h3, _, r_off, r_on = events("anomaly_r40_drop_res", "anomaly_alt_r40", policy)
    out.append(
        f"H3 event cut at R=40 drop 0.2: {h3:.1%} vs 75% of comms-off {0.75 * h1b:.1%}  "
        f"{verdict(h3 >= 0.75 * h1b)}"
    )

    out.append("Reported (vs reservations only, anomaly unless named):")
    for arm, label in (
        ("anomaly_halo", "halo (2D)"),
        ("anomaly_alt1", "one cruise layer"),
        ("anomaly_alt_only", "altitude, no reservations"),
    ):
        c, pv, a, b = events("anomaly_res", arm, policy)
        line, _ = cost_line("anomaly_res", arm, policy, f"    {label}")
        out.append(f"    {label}: events {c:.1%} ({mean(a):.1f} -> {mean(b):.1f}), p = {pv:.4f}")
        out.append(line)
    for base, arm, label in (
        ("nominal_res", "nominal_halo", "halo, nominal"),
        ("energy_scarce_res", "energy_scarce_alt1", "one cruise layer, energy_scarce"),
    ):
        line, _ = cost_line(base, arm, policy, f"    {label}")
        out.append(line)
    for key in ("climb_ticks", "cruise_distance", "against_rule_share",
                "reservation_waits", "reservation_detour", "reservation_failures"):
        vals = [float(s[key] or 0) for s in rows[("anomaly_alt", policy)].values()]
        out.append(f"    {key} (anomaly_alt, mean/run): {mean(vals):.3f}")
    for arm in ("anomaly_res", "anomaly_halo"):
        vals = [float(s["reservation_detour"] or 0) for s in rows[(arm, policy)].values()]
        waits = [float(s["reservation_waits"] or 0) for s in rows[(arm, policy)].values()]
        out.append(f"    {arm}: detour {mean(vals):.2f}, waits {mean(waits):.2f} per run")
    out.append("")

text = "\n".join(out)
(RUNS / "analysis").mkdir(exist_ok=True)
(RUNS / "analysis" / "hypotheses.txt").write_text(text, encoding="utf-8")
print(text)
