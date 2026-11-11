"""Regenerate every citable table and figure from the runs already on disk, in one command.

No simulation (except `ppo`'s 3-seed sanity check, which its scorer always ran): each
entry reruns one readout script over a stored campaign. The registry below is the map
from experiment to config, run directory, readout and Finding number; a campaign that is
not on disk is reported as missing, never silently skipped.

    python experiments/reproduce.py                 # everything
    python experiments/reproduce.py --list          # the registry, nothing run
    python experiments/reproduce.py --only prior,regime

Each readout's console output goes to `data/runs/reproduce/<id>.log`; the readouts write
their own tables and figures where they always have (`<runs>/analysis/`, `report.md`, ...).
`data/runs/reproduce/index.md` lists what ran, what failed and what was missing.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"


@dataclass(frozen=True)
class Readout:
    id: str
    findings: str
    configs: tuple[str, ...]  # under experiments/configs/
    runs: tuple[str, ...]  # under data/runs/; all must exist
    args: tuple[str, ...]  # the command, after `python`
    what: str


def _analyze(runs: str, baseline: str) -> tuple[str, ...]:
    return ("experiments/analyze.py", "--runs", f"data/runs/{runs}", "--baseline", baseline)


# Citable campaigns only: scratch prototypes (`data/runs/scratch_*`) are never cited, and
# superseded campaigns (baselines_v2/v3, commitment, comms_v1) were replaced by the ones
# here. Order follows the Findings.
REGISTRY: tuple[Readout, ...] = (
    Readout("baselines", "1, 19-20", ("baselines.yaml",), ("baselines_v4",),
            _analyze("baselines_v4", "nearest"),
            "bid policies x scenarios after the charging fix"),
    Readout("commitment", "18, 20", ("commitment.yaml",), ("commitment_v2",),
            _analyze("commitment_v2", "urgency"), "commitment beats scoring"),
    Readout("robustness", "21", ("robustness.yaml",), ("robustness",),
            _analyze("robustness", "urgency"), "preemption across seven factors"),
    Readout("trust_readings", "25", ("trust_readings.yaml",), ("trust_readings",),
            ("experiments/trust_readings.py", "--runs", "data/runs/trust_readings"),
            "trust with measured readings, cross-check share sweep"),
    Readout("shock", "26", ("shock.yaml",), ("shock",),
            ("experiments/recovery.py", "--runs", "data/runs/shock"), "recovery after a shock"),
    Readout("comms", "30", ("comms.yaml",), ("comms",),
            _analyze("comms", "nearest"), "coordination under range-limited comms"),
    Readout("reservations", "32", ("reservations.yaml",), ("reservations",),
            ("experiments/reservations.py", "--runs", "data/runs/reservations"),
            "space-time reservations"),
    Readout("ppo", "33", ("ppo_commitment.yaml",), ("ppo_commitment",),
            ("experiments/rl/score_ppo.py", "--runs", "data/runs/ppo_commitment"),
            "PPO bounded check"),
    Readout("optimal", "34", ("optimal.yaml",), ("optimal",),
            _analyze("optimal", "urgency+preempt"), "Hungarian vs greedy resolver"),
    Readout("dose", "35", ("preempt_dose.yaml",), ("preempt_dose",),
            ("experiments/dose.py", "--runs", "data/runs/preempt_dose"),
            "preemption dose-response"),
    Readout("trust_targeted", "36", ("trust_targeted.yaml",), ("trust_targeted",
                                                               "trust_readings"),
            ("experiments/trust_targeted.py", "--runs", "data/runs/trust_targeted",
             "--reference", "data/runs/trust_readings"), "targeted cross-checks"),
    Readout("altitude", "38", ("altitude.yaml",), ("altitude",),
            ("experiments/altitude.py", "--runs", "data/runs/altitude"), "2.5D altitude layers"),
    Readout("cbba", "40", ("cbba.yaml", "cbba_sweep.yaml"), ("cbba", "cbba_sweep"),
            ("experiments/cbba.py", "--runs", "data/runs/cbba", "--sweep",
             "data/runs/cbba_sweep"), "CBBA bundles"),
    Readout("prior", "43-44", ("prior_commitment.yaml", "preempt_reauction.yaml",
                               "value_spread.yaml"), ("prior_commitment", "value_spread"),
            ("experiments/prior.py",), "published commitment strategies, H1-H4"),
    Readout("prior_confirm", "44", ("preempt_reauction_confirm.yaml",), ("prior_commitment",),
            ("experiments/prior.py", "--confirm"), "two-sided rule on fresh seeds 21-40"),
    Readout("robust", "45", ("robustness_pr.yaml",), ("robustness_pr",),
            ("experiments/robust.py",), "two-sided rule: robustness + bid noise"),
    Readout("comms_pr", "46", ("comms_pr.yaml",), ("comms_pr",),
            ("experiments/comms_pr.py",), "re-auction under range-limited comms"),
    Readout("decommit", "47-48", ("decommit_cost.yaml", "decommit_keep.yaml"),
            ("decommit_cost",), ("experiments/decommit.py",), "decommitment-cost sweep"),
    Readout("decommit_priced", "51", ("decommit_priced.yaml",),
            ("decommit_priced", "decommit_cost", "decommit_keep"),
            ("experiments/decommit_priced.py",), "cost-aware two-sided rule (ADR 0023)"),
    Readout("regime", "49", ("regime_map.yaml",), ("regime_map", "robustness_pr",
                                                   "prior_commitment"),
            ("experiments/regime.py",), "W/S predicts the regime map"),
    Readout("benchmark", "ADR 0022", (), ("benchmark_v1",),
            ("experiments/benchmark.py", "score"), "benchmark suite v1 leaderboard"),
)


def run(entry: Readout, logs: Path) -> tuple[str, float]:
    missing = [r for r in entry.runs if not (RUNS / r).is_dir()]
    if missing:
        return f"missing {', '.join(f'data/runs/{m}' for m in missing)}", 0.0
    started = time.perf_counter()
    with (logs / f"{entry.id}.log").open("w", encoding="utf-8") as log:
        code = subprocess.call([sys.executable, *entry.args], cwd=ROOT, stdout=log,
                               stderr=subprocess.STDOUT)
    return ("ok" if code == 0 else f"FAILED (exit {code})"), time.perf_counter() - started


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="comma-separated ids")
    parser.add_argument("--list", action="store_true", help="print the registry and exit")
    args = parser.parse_args()
    known = {e.id for e in REGISTRY}
    only = set(args.only.split(",")) if args.only else known
    if unknown := only - known:
        raise SystemExit(f"unknown ids {sorted(unknown)}; known: {sorted(known)}")
    chosen = [e for e in REGISTRY if e.id in only]

    if args.list:
        for e in chosen:
            print(f"{e.id:<15} F{e.findings:<9} data/runs/{e.runs[0]:<17} "
                  f"python {' '.join(e.args)}")
        return 0

    logs = RUNS / "reproduce"
    logs.mkdir(parents=True, exist_ok=True)
    lines = ["# Reproduction index", "", "| id | Findings | configs | runs | command | "
             "status | s |", "|---|---|---|---|---|---|---|"]
    failed = 0
    for e in chosen:
        status, secs = run(e, logs)
        failed += status != "ok"
        print(f"  {status:<10.10} {e.id:<15} {secs:6.1f}s  {e.what}")
        lines.append(f"| {e.id} | {e.findings} | {', '.join(e.configs) or '—'} | "
                     f"{', '.join(e.runs)} | `python {' '.join(e.args)}` | {status} | "
                     f"{secs:.0f} |")
    (logs / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\n{len(chosen) - failed}/{len(chosen)} readouts regenerated; "
          f"index: {logs / 'index.md'}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
