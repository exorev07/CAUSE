"""Reservations: score the pre-registered hypotheses H1a, H1b, H2, H3 (Finding 32).

Reads a campaign built from `configs/reservations.yaml` (ADR 0014 section 8).
Each `_res` scenario is paired with its twin by (policy, seed); tests are
one-sided Wilcoxon signed-rank on the paired runs. ASCII output only.

    python experiments/reservations.py --runs data/runs/reservations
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

rows: dict[tuple[str, str], dict[int, dict]] = defaultdict(dict)
for f in RUNS.glob("*/summary.json"):
    s = json.loads(f.read_text(encoding="utf-8"))
    rows[(s["scenario"], s["policy"])][s["seed"]] = s
policies = sorted({p for _, p in rows})


def paired(base: str, policy: str, key: str) -> tuple[list[float], list[float]]:
    off, on = rows[(base, policy)], rows[(base + "_res", policy)]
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


out: list[str] = []
for policy in policies:
    out.append(f"=== {policy} ===")
    n = len(rows[("anomaly", policy)])

    off, on = paired("anomaly", policy, "vertex_conflicts")
    off2, on2 = paired("anomaly", policy, "swap_conflicts")
    cells_off = [a + b for a, b in zip(off, off2, strict=True)]
    cells_on = [a + b for a, b in zip(on, on2, strict=True)]
    h1a = cut(cells_off, cells_on)
    out.append(
        f"H1a vertex+swap cut, anomaly: {h1a:.1%} "
        f"({sum(cells_off):.0f} -> {sum(cells_on):.0f} over {n} seeds)  "
        f"[>= 95%] {verdict(h1a >= 0.95)}"
    )

    ev_off, ev_on = paired("anomaly", policy, "separation_events")
    h1b, p = cut(ev_off, ev_on), p_value(ev_off, ev_on)
    out.append(
        f"H1b separation-event cut, anomaly: {h1b:.1%} "
        f"(mean {mean(ev_off):.1f} -> {mean(ev_on):.1f}/run), p = {p:.4f}  "
        f"[>= 70%, p < 0.05] {verdict(h1b >= 0.70 and p < 0.05)}"
    )
    for level in ("tight", "loose"):
        a, b = paired("anomaly", policy, f"separation_events_{level}")
        out.append(f"    sensitivity {level}: {cut(a, b):.1%} ({sum(a):.0f} -> {sum(b):.0f})")
    for where in ("asset", "en_route", "base_zone"):
        a, b = paired("anomaly", policy, f"separation_{where}")
        out.append(f"    where {where}: {sum(a):.0f} -> {sum(b):.0f}")

    for base in ("nominal", "anomaly"):
        c_off, c_on = paired(base, policy, "completion_rate")
        l_off, l_on = paired(base, policy, "mean_latency_ticks")
        g_off, g_on = paired(base, policy, "drones_grounded")
        dc = 100 * (mean(c_on) - mean(c_off))
        dl = mean(l_on) / mean(l_off) - 1
        ok = abs(dc) <= 1.0 and dl <= 0.05 and sum(g_on) <= sum(g_off)
        out.append(
            f"H2 cost, {base}: completion {dc:+.2f} pts, latency {dl:+.1%}, "
            f"grounded {sum(g_off):.0f} -> {sum(g_on):.0f}  "
            f"[|d| <= 1 pt, <= +5%, not up] {verdict(ok)}"
        )

    r_off, r_on = paired("anomaly_r40_drop", policy, "separation_events")
    h3 = cut(r_off, r_on)
    ok = h3 >= 0.5 * h1b
    out.append(
        f"H3 event cut at R=40 drop 0.2: {h3:.1%} vs half of comms-off {0.5 * h1b:.1%}  "
        f"{verdict(ok)}"
    )
    inv_off, inv_on = paired("anomaly_r40_drop", policy, "separation_invisible")
    out.append(f"    invisible (different components): {sum(inv_off):.0f} -> {sum(inv_on):.0f}")
    s_off, s_on = paired("anomaly_r25", policy, "separation_events")
    out.append(f"    R=25 (reported): {cut(s_off, s_on):.1%} ({sum(s_off):.0f} -> {sum(s_on):.0f})")

    for key in ("reservation_waits", "reservation_detour", "reservation_replans",
                "reservation_failures", "reservation_entries_per_drone_tick"):
        _, b = paired("anomaly", policy, key)
        out.append(f"    {key} (anomaly, mean/run): {mean(b):.2f}")
    out.append("")

text = "\n".join(out)
(RUNS / "analysis").mkdir(exist_ok=True)
(RUNS / "analysis" / "hypotheses.txt").write_text(text, encoding="utf-8")
print(text)
