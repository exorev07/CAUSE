"""CAUSE as a benchmark: run commitment strategies through the frozen suite and score them.

The suite (`experiments/benchmark/suite_v1.yaml`, ADR 0022) is 37 worlds in four groups,
20 seeds x 4000 ticks, bid function fixed at `urgency`. A strategy is scored per world by
ADR 0019's composite against firm commitment (`urgency`), paired by seed; each world also
reports the firm fleet's W/S (ADR 0021), which says where on the regime axis it sits.

    python experiments/benchmark.py check                       # suite hashes still match
    python experiments/benchmark.py import                      # reuse matching stored runs
    python experiments/benchmark.py run --jobs 8                # simulate what is missing
    python experiments/benchmark.py run --strategy urgency+mine --jobs 8
    python experiments/benchmark.py verify --sample 12          # stored runs still reproduce
    python experiments/benchmark.py score                       # leaderboard.md / .csv / fig

`run` always includes firm, because every score is paired against it. Output goes to
`data/runs/benchmark_v1/` unless `--out` says otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from collections.abc import Iterable
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import MISSING, asdict, dataclass, fields, is_dataclass, replace
from pathlib import Path
from typing import Any

import matplotlib
import numpy as np
import pandas as pd
import yaml

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from analyze import _print, _save, _style  # noqa: E402
from cause.config import SimConfig  # noqa: E402
from cause.sim import (  # noqa: E402
    Simulation,
    auction_of,
    build_commitment_policy,
    build_idle_policy,
    build_policy,
    split_policy_spec,
)
from prior import ALPHA, composite  # noqa: E402
from regime import queue_ratio  # noqa: E402
from run_experiment import RunSpec, apply_overrides, execute  # noqa: E402

SUITE = ROOT / "experiments" / "benchmark" / "suite_v1.yaml"
# Campaigns whose runs were made on suite worlds (ADR 0022 §4). `import` takes a run only
# when its config matches exactly, so listing a campaign here can never smuggle in a
# different world.
SOURCES = ("prior_commitment", "robustness_pr", "comms_pr", "regime_map")
METRICS = ("weighted_anomaly_response_ticks", "mean_latency_ticks", "drones_grounded",
           "reallocations_per_task", "completion_rate")


# --------------------------------------------------------------------------- #
# The suite
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Suite:
    name: str
    title: str
    ticks: int
    seeds: tuple[int, ...]
    reference: str
    strategies: tuple[str, ...]
    groups: tuple[str, ...]
    scenarios: dict[str, dict[str, Any]]  # name -> {group, overrides, sha256}

    @classmethod
    def load(cls, path: Path = SUITE) -> Suite:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(
            name=raw["name"],
            title=raw.get("title", raw["name"]),
            ticks=int(raw["ticks"]),
            seeds=tuple(range(1, int(raw["seeds"]) + 1)),
            reference=raw["reference"],
            strategies=tuple(raw["strategies"]),
            groups=tuple(raw["groups"]),
            scenarios=raw["scenarios"],
        )

    def config(self, scenario: str, seed: int, strategy: str) -> SimConfig:
        """The exact config `run_experiment.execute` builds for this run."""
        overrides = self.scenarios[scenario]["overrides"]
        config = apply_overrides(SimConfig(seed=seed), overrides)
        return apply_overrides(config, {"auction.resolver": auction_of(strategy)})

    def spec(self, scenario: str, seed: int, strategy: str, out: Path) -> RunSpec:
        overrides = tuple(sorted(self.scenarios[scenario]["overrides"].items()))
        return RunSpec(policy=strategy, scenario=scenario, seed=seed, ticks=self.ticks,
                       out_root=out, overrides=overrides)

    def by_group(self) -> list[tuple[str, list[str]]]:
        return [(g, [s for s, v in self.scenarios.items() if v["group"] == g])
                for g in self.groups]


def config_hash(config: SimConfig) -> str:
    """SHA-256 of the resolved world, seed zeroed: the suite's frozen identity (ADR 0022 §2)."""
    blob = json.dumps(asdict(replace(config, seed=0)), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def world_hash(suite: Suite, scenario: str) -> str:
    return config_hash(apply_overrides(SimConfig(seed=0), suite.scenarios[scenario]["overrides"]))


def refusal(suite: Suite, scenario: str, strategy: str) -> str | None:
    """Why the simulator refuses this cell, or None. Building a Simulation is ~10 ms."""
    config = suite.config(scenario, 0, strategy)
    bid, idle, commitment = split_policy_spec(strategy)
    try:
        Simulation(config, policy=build_policy(bid, config),
                   idle_policy=build_idle_policy(idle, config),
                   commitment_policy=build_commitment_policy(commitment, config))
    except ValueError as exc:
        return str(exc)
    return None


def cmd_check(suite: Suite, _: argparse.Namespace) -> int:
    bad = [s for s in suite.scenarios if world_hash(suite, s) != suite.scenarios[s]["sha256"]]
    for s in bad:
        _print(f"  CHANGED  {s}: suite {suite.scenarios[s]['sha256'][:12]}, "
               f"code {world_hash(suite, s)[:12]}")
    _print(f"{len(suite.scenarios) - len(bad)}/{len(suite.scenarios)} suite worlds unchanged")
    return 1 if bad else 0


# --------------------------------------------------------------------------- #
# import: reuse stored runs made on the same worlds
# --------------------------------------------------------------------------- #


def _defaults(cls: type) -> dict[str, Any]:
    """Every field's default, nested, as `asdict` would write it."""
    out: dict[str, Any] = {}
    for f in fields(cls):
        if f.default is not MISSING:
            value = f.default
        elif f.default_factory is not MISSING:
            value = f.default_factory()
        else:
            continue
        out[f.name] = asdict(value) if is_dataclass(value) else value
    return out


def same_config(stored: dict[str, Any], expected: dict[str, Any],
                defaults: dict[str, Any]) -> bool:
    """Equal, except a key the stored run predates may be missing if it is at its default.

    Fields added after a campaign (bid noise, decommit cost) were each verified
    byte-identical when off, so a run made before the field existed is the run it would
    make now. `verify` re-simulates imported runs to check that claim, not trust it.
    """
    for key, value in expected.items():
        if key not in stored:
            if defaults.get(key, MISSING) != value:
                return False
        elif isinstance(value, dict):
            sub = defaults.get(key) if isinstance(defaults.get(key), dict) else {}
            if not isinstance(stored[key], dict) or not same_config(stored[key], value, sub):
                return False
        elif stored[key] != value:
            return False
    return set(stored) <= set(expected)


def _link_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        try:
            os.link(f, dst / f.name)
        except OSError:  # another volume, or a filesystem without hard links
            shutil.copy2(f, dst / f.name)


def cmd_import(suite: Suite, args: argparse.Namespace) -> int:
    defaults = _defaults(SimConfig)
    imported = mismatched = 0
    for scenario in suite.scenarios:
        for strategy in suite.strategies:
            for seed in suite.seeds:
                dst = args.out / f"{scenario}__{strategy}__s{seed}"
                if (dst / "summary.json").is_file():
                    continue
                expected = json.loads(json.dumps(asdict(suite.config(scenario, seed, strategy))))
                for source in args.sources:
                    src = args.root / source / dst.name
                    if not (src / "summary.json").is_file():
                        continue
                    stored = json.loads((src / "config.json").read_text(encoding="utf-8"))
                    if same_config(stored, expected, defaults):
                        _link_tree(src, dst)
                        imported += 1
                        break
                    mismatched += 1
    _print(f"imported {imported} runs into {args.out}; {mismatched} same-named runs "
           "skipped because their config differs")
    return 0


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #


def cmd_run(suite: Suite, args: argparse.Namespace) -> int:
    strategies = list(dict.fromkeys([suite.reference, *(args.strategy or suite.strategies)]))
    for s in strategies:
        split_policy_spec(s)  # an unknown name fails here, not in a worker
    scenarios = args.scenarios.split(",") if args.scenarios else list(suite.scenarios)
    refused = {(sc, st): why for sc in scenarios for st in strategies
               if (why := refusal(suite, sc, st))}
    specs = [suite.spec(sc, seed, st, args.out)
             for sc in scenarios for seed in suite.seeds for st in strategies
             if (sc, st) not in refused]
    todo = [s for s in specs if not (s.run_dir / "summary.json").is_file()]
    _print(f"\n  suite     {suite.name}\n  strategies {', '.join(strategies)}\n"
           f"  runs      {len(specs)} applicable, {len(todo)} to run, "
           f"{len(refused)} cells refused (n/a)\n  output    {args.out}\n")
    if args.dry_run or not todo:
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(execute, s) for s in todo]
        for done, future in enumerate(as_completed(futures), start=1):
            s = future.result()
            if done % 20 == 0 or done == len(todo):
                _print(f"  [{done:>4}/{len(todo)}]  {s['scenario']:<22} {s['policy']:<28} "
                       f"seed {s['seed']:<3} ({time.perf_counter() - started:.0f}s)")
    return 0


# --------------------------------------------------------------------------- #
# verify: stored runs must still reproduce byte for byte
# --------------------------------------------------------------------------- #


def _sample(run_dirs: list[Path], n: int) -> list[Path]:
    """A deterministic spread over strategies and groups: sort by a hash, take n."""
    def key(p: Path) -> str:
        return hashlib.blake2b(p.name.encode(), digest_size=8).hexdigest()
    return sorted(run_dirs, key=key)[:n]


def _same_run(a: Path, b: Path) -> list[str]:
    diffs = []
    for f in sorted(p.name for p in a.iterdir()):
        if f == "summary.json":
            # Every key the stored run recorded must match; a key added to the summary
            # after it was made (item 18's `decommit_held_ticks`) is not a difference.
            sa, sb = (json.loads((d / f).read_text(encoding="utf-8")) for d in (a, b))
            sa.pop("wall_seconds", None)
            if any(sb.get(k, MISSING) != v for k, v in sa.items()):
                diffs.append(f)
        elif f == "config.json":
            continue  # may predate a field (see `same_config`); the outputs decide
        elif (a / f).read_bytes() != (b / f).read_bytes():
            diffs.append(f)
    return diffs


def cmd_verify(suite: Suite, args: argparse.Namespace) -> int:
    runs = [p.parent for p in args.out.glob("*/summary.json")]
    if not runs:
        _print(f"no runs under {args.out}")
        return 1
    chosen = _sample(runs, args.sample)
    tmp = args.out.parent / f"_{args.out.name}_verify"
    shutil.rmtree(tmp, ignore_errors=True)
    specs = []
    for d in chosen:
        s = json.loads((d / "summary.json").read_text(encoding="utf-8"))
        specs.append(suite.spec(s["scenario"], s["seed"], s["policy"], tmp))
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(execute, specs))
    failed = 0
    for d in chosen:
        diffs = _same_run(d, tmp / d.name)
        failed += bool(diffs)
        _print(f"  {'ok  ' if not diffs else 'DIFF'}  {d.name}"
               + (f"  ({', '.join(diffs)})" if diffs else ""))
    shutil.rmtree(tmp, ignore_errors=True)
    _print(f"{len(chosen) - failed}/{len(chosen)} re-simulated runs identical")
    return 1 if failed else 0


# --------------------------------------------------------------------------- #
# score
# --------------------------------------------------------------------------- #


def load_summaries(runs: Path) -> pd.DataFrame:
    rows = []
    for path in runs.glob("*/summary.json"):
        s = json.loads(path.read_text(encoding="utf-8"))
        rows.append({"scenario": s["scenario"], "policy": s["policy"], "seed": s["seed"],
                     **{k: s.get(k) for k in METRICS}})
    if not rows:
        raise SystemExit(f"no runs under {runs}")
    return pd.DataFrame(rows)


def short(strategy: str) -> str:
    return strategy.removeprefix("urgency+") if strategy != "urgency" else "firm"


def score(suite: Suite, runs: Path, strategies: Iterable[str]) -> pd.DataFrame:
    df = load_summaries(runs)
    df = df[df.seed.isin(suite.seeds)]
    rows = []
    for group, scenarios in suite.by_group():
        for sc in scenarios:
            block = df[df.scenario == sc]
            firm_seeds = set(block[block.policy == suite.reference].seed)
            ws = (queue_ratio(runs, sc, firm_seeds)
                  if len(firm_seeds) == len(suite.seeds) else np.nan)
            for st in strategies:
                n = int((block.policy == st).sum())
                base = {"group": group, "scenario": sc, "ws": ws, "strategy": st, "n": n}
                if st != suite.reference and refusal(suite, sc, st):
                    rows.append({**base, "status": "n/a"})
                    continue
                if n < len(suite.seeds) or len(firm_seeds) < len(suite.seeds):
                    rows.append({**base, "status": "incomplete"})
                    continue
                grounded = int(block[block.policy == st].drones_grounded.sum())
                if st == suite.reference:
                    rows.append({**base, "status": "reference", "grounded": grounded})
                    continue
                c = composite(df, sc, st, suite.reference)
                status = ("win" if c["p"] < ALPHA and c["pct"] < 0 else
                          "loss" if c["p"] < ALPHA else "tie")
                rows.append({**base, "status": status, "pct": c["pct"], "ci": c["ci"],
                             "p": c["p"], "grounded": grounded})
    return pd.DataFrame(rows)


def _cell(r: pd.Series) -> str:
    if r.status in ("n/a", "reference"):
        return "n/a" if r.status == "n/a" else "0"
    if r.status == "incomplete":
        return f"({r.n}/20)"
    return f"{r.pct:+.1f}%{'*' if r.p < ALPHA else ''}"


def leaderboard(suite: Suite, table: pd.DataFrame, strategies: list[str]) -> list[str]:
    others = [s for s in strategies if s != suite.reference]
    head = "| World | W/S | " + " | ".join(short(s) for s in others) + " |"
    lines = [f"# {suite.title} leaderboard", "",
             "Composite vs firm commitment (`urgency`), ADR 0019: mean of the paired % "
             "changes in weighted anomaly response and mean latency, 20 seeds; negative is "
             "better, * p < 0.05. W/S is the firm fleet's mean wait over mean service "
             "(ADR 0021): above 1, preemption should beat re-auction (Finding 49). "
             "n/a: the simulator refuses that strategy in that world.", ""]
    for group, scenarios in suite.by_group():
        lines += [f"## {group}", "", head, "|---|---|" + "---|" * len(others)]
        for sc in scenarios:
            rows = table[table.scenario == sc].set_index("strategy")
            ws = rows.ws.iloc[0]
            cells = [_cell(rows.loc[s]) if s in rows.index else "" for s in others]
            lines.append(f"| `{sc}` | {ws:.2f} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Summary", "",
              "| Strategy | wins | ties | losses | n/a | " +
              " | ".join(f"mean, {g}" for g in suite.groups) + " | grounded |",
              "|---|---|---|---|---|" + "---|" * len(suite.groups) + "---|"]
    for s in others:
        rows = table[table.strategy == s]
        count = rows.status.value_counts()
        means = []
        for g in suite.groups:
            scored = rows[(rows.group == g) & rows.status.isin(["win", "tie", "loss"])]
            means.append(f"{scored.pct.mean():+.1f}%" if len(scored) else "n/a")
        lines.append(f"| `{s}` | {count.get('win', 0)} | {count.get('tie', 0)} | "
                     f"{count.get('loss', 0)} | {count.get('n/a', 0)} | "
                     + " | ".join(means) + f" | {int(rows.grounded.fillna(0).sum())} |")
    incomplete = table[table.status == "incomplete"]
    if len(incomplete):
        lines += ["", f"{len(incomplete)} cells incomplete; run `benchmark.py run` first."]
    return lines


def figure(suite: Suite, table: pd.DataFrame, strategies: list[str], out: Path) -> None:
    scored = table[table.status.isin(["win", "tie", "loss"])]
    if scored.empty:
        return
    _style()
    fig, ax = plt.subplots(figsize=(5.2, 3.4))
    ax.axhline(0, color="0.4", lw=0.8)
    ax.axvline(1.0, color="0.4", lw=0.8, ls="--")
    for i, s in enumerate(x for x in strategies if x != suite.reference):
        rows = scored[scored.strategy == s]
        ax.scatter(rows.ws, rows.pct, s=14, color=f"C{i}", label=short(s), alpha=0.85)
    ax.set_xscale("log")
    ax.set_xlabel("firm fleet W/S (wait / service), log scale")
    ax.set_ylabel("composite vs firm, %")
    ax.legend(frameon=False, fontsize=7, loc="best")
    _save(fig, out, "leaderboard")


def cmd_score(suite: Suite, args: argparse.Namespace) -> int:
    present = set(load_summaries(args.out).policy)
    strategies = [suite.reference] + [s for s in suite.strategies if s != suite.reference]
    strategies += sorted(present - set(strategies))  # a new strategy joins the table
    table = score(suite, args.out, strategies)
    lines = leaderboard(suite, table, strategies)
    (args.out / "leaderboard.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    table.to_csv(args.out / "leaderboard.csv", index=False)
    figure(suite, table, strategies, args.out)
    _print("\n".join(lines))
    _print(f"\nwritten: {args.out / 'leaderboard.md'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["check", "import", "run", "verify", "score"])
    parser.add_argument("--suite", type=Path, default=SUITE)
    parser.add_argument("--out", type=Path, help="default data/runs/<suite name>")
    parser.add_argument("--root", type=Path, default=ROOT / "data" / "runs",
                        help="import: where the source campaigns live")
    parser.add_argument("--sources", nargs="+", default=list(SOURCES))
    parser.add_argument("--strategy", action="append",
                        help="run: a strategy spec (repeatable); default the suite's six")
    parser.add_argument("--scenarios", help="run: comma-separated subset")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--sample", type=int, default=12, help="verify: runs to re-simulate")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    suite = Suite.load(args.suite)
    args.out = args.out or ROOT / "data" / "runs" / suite.name
    commands = {"check": cmd_check, "import": cmd_import, "run": cmd_run,
                "verify": cmd_verify, "score": cmd_score}
    return commands[args.command](suite, args)


if __name__ == "__main__":
    raise SystemExit(main())
