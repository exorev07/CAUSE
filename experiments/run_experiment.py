"""Headless experiment runner: a config file in, a directory of runs out.

The unit of work is a **run**: one (policy, scenario, seed) triple, simulated for
a fixed number of ticks, producing `data/runs/<experiment>/<run_id>/` with the
four files `MetricsLogger` already writes. The unit of *analysis* is a condition:
all seeds for one (policy, scenario) pair, aggregated by `analyze.py`.

Three properties this file exists to guarantee:

1. **Every number traces to a directory.** Nothing is printed that is not also
   on disk, and each run directory carries the exact `config.json` that produced
   it. This is the rule from docs/roadmap.md that keeps the paper honest.
2. **Conditions differ only in the variable under test.** The same seed list is
   used across every policy, so policy A and policy B see an identical world --
   same obstacle layout, same assets, same weather. Comparing policies across
   different worlds would measure the worlds.
3. **Reruns are free.** A run whose directory already has `summary.json` is
   skipped unless `--force`, so a campaign interrupted at hour three resumes
   rather than restarting.

Usage:

    python experiments/run_experiment.py --config experiments/configs/baselines.yaml
    python experiments/run_experiment.py --config ... --jobs 4
    python experiments/run_experiment.py --policies fixed,nearest --seeds 5 --ticks 3000
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

# The package lives under backend/, which is not importable by default when this
# script is run directly from the repo root.
_REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_REPO_ROOT / "backend"))

from cause.config import SimConfig  # noqa: E402
from cause.metrics import MetricsLogger  # noqa: E402
from cause.sim import (  # noqa: E402
    COMMITMENT_POLICIES,
    IDLE_POLICIES,
    POLICIES,
    Simulation,
    auction_of,
    build_commitment_policy,
    build_idle_policy,
    build_policy,
    split_policy_spec,
)
from cause.tasks import inject_region_priority  # noqa: E402

DEFAULT_OUT = _REPO_ROOT / "data" / "runs"


# --------------------------------------------------------------------------- #
# Scenarios
# --------------------------------------------------------------------------- #

# A scenario is a named set of config overrides. They live here rather than in
# JSON files because they are *experiment conditions*, not demo content: each one
# exists to answer a question, and the comment saying which question is the part
# that matters. Demo scenarios for the dashboard are a separate concern (Step 4).
#
# Overrides are expressed as dotted paths into the nested SimConfig, e.g.
# "assets.count" -> SimConfig.assets.count.
SCENARIOS: dict[str, dict[str, Any]] = {
    # The reference condition. Everything else is a perturbation of this.
    "nominal": {},
    # Does the advantage of a better bid formula grow when the fleet is
    # saturated? More assets decaying faster than ten drones can service.
    "stress": {
        "assets.count": 110,
        "assets.uncertainty_rate_max": 0.0040,
    },
    # Half the fleet, same world. Tests graceful degradation: with fewer bidders
    # per task the auction has less to choose from, so a smarter bid should
    # matter more, not less.
    "sparse_fleet": {
        "drones.count": 5,
    },
    # An energy budget that actually binds: drones hit the return threshold,
    # recharge mid-run and come off the dock only when the sortie is feasible.
    # Replaces `low_battery` (drain 0.020, charge 0.5), which never took a drone
    # below 65% and so matched nominal to three decimals (docs/paper/notes.md).
    "energy_scarce": {
        "drones.drain_move": 0.08,
        "drones.charge_rate": 0.3,
    },
    # Does value-aware bidding pay off once tasks differ in urgency? `stress`
    # plus seeded anomaly spikes (ADR 0008). Under spare capacity nearest
    # reaches everything quickly anyway, so the saturated world is the test.
    "anomaly": {
        "assets.count": 110,
        "assets.uncertainty_rate_max": 0.0040,
        "anomalies.rate": 0.01,
    },
    # The same anomaly stream in the other load regimes, so commitment policies
    # (ADR 0011) are measured where each one should and should not pay: spare
    # capacity, half the fleet, and a binding energy budget.
    "anomaly_spare": {
        "anomalies.rate": 0.01,
    },
    "anomaly_sparse": {
        "drones.count": 5,
        "anomalies.rate": 0.01,
    },
    "anomaly_scarce": {
        "drones.drain_move": 0.08,
        "drones.charge_rate": 0.3,
        "anomalies.rate": 0.01,
    },
    # Recovery after a shock (Initial-Plan stress test). The world is nominal;
    # the shock itself is in SHOCKS. Nominal, not `stress`, because recovery needs
    # an equilibrium to return to and a saturated fleet never has one.
    "shock": {},
    "shock_sparse": {"drones.count": 5},
    # The same, but the shock hits one quadrant. A whole-map shock raises every
    # asset equally, so every bid formula is nearest; a local one gives a
    # value-aware score something to prefer.
    "shock_region": {},
    "shock_region_sparse": {"drones.count": 5},
}


@dataclass(frozen=True)
class Shock:
    """An `inject_stress` at a fixed tick, over the whole map or one rectangle.

    Kept out of SCENARIOS because those are SimConfig overrides and a shock is an
    *event* during the run, not a different world. Applied through the same
    `inject_region_priority` door the dashboard's stress button uses.
    """

    tick: int
    priority: int
    # (x0, y0, x1, y1) as fractions of the grid, half-open; None = whole map.
    region: tuple[float, float, float, float] | None = None


_QUADRANT = (0.0, 0.0, 0.5, 0.5)
SHOCKS: dict[str, Shock] = {
    "shock": Shock(3000, 3),
    "shock_sparse": Shock(3000, 3),
    # Priority 5 (+0.95) because a quarter of the map at priority 3 barely moves
    # the fleet-wide mean the recovery metric is read from.
    "shock_region": Shock(3000, 5, _QUADRANT),
    "shock_region_sparse": Shock(3000, 5, _QUADRANT),
}


def shock_cells(sim: Simulation, shock: Shock) -> list[tuple[int, int]]:
    """Asset cells the shock covers."""
    cells = [(a.cell[0], a.cell[1]) for a in sim.state.assets.values()]
    if shock.region is None:
        return cells
    w, h = sim.config.grid.width, sim.config.grid.height
    x0, y0, x1, y1 = shock.region
    return [(x, y) for x, y in cells if x0 * w <= x < x1 * w and y0 * h <= y < y1 * h]


def apply_overrides(config: SimConfig, overrides: dict[str, Any]) -> SimConfig:
    """Return a new SimConfig with dotted-path overrides applied.

    SimConfig and its children are frozen dataclasses, so this rebuilds the
    affected sub-configs with `replace()` rather than mutating. Frozen configs
    are what make a run's `config.json` trustworthy: nothing can edit the config
    halfway through a run.
    """
    # Group by sub-config so each one is rebuilt once, not once per field.
    nested: dict[str, dict[str, Any]] = {}
    top: dict[str, Any] = {}
    for path, value in overrides.items():
        head, _, tail = path.partition(".")
        if tail:
            nested.setdefault(head, {})[tail] = value
        else:
            top[head] = value

    for section, fields in nested.items():
        if not hasattr(config, section):
            raise KeyError(f"unknown config section {section!r} in scenario overrides")
        sub = getattr(config, section)
        for name in fields:
            if not hasattr(sub, name):
                raise KeyError(f"unknown config field {section}.{name!r}")
        top[section] = replace(sub, **fields)

    for name in top:
        if not hasattr(config, name):
            raise KeyError(f"unknown config field {name!r}")
    return replace(config, **top)


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RunSpec:
    """One simulation to execute. Fully determines its own output."""

    policy: str
    scenario: str
    seed: int
    ticks: int
    out_root: Path
    # Set for scenarios a campaign file defines itself (`define_scenarios`),
    # which worker processes cannot look up in SCENARIOS. Carried as sorted
    # pairs so the spec stays hashable and picklable.
    overrides: tuple[tuple[str, Any], ...] | None = None

    @property
    def run_id(self) -> str:
        return f"{self.scenario}__{self.policy}__s{self.seed}"

    @property
    def run_dir(self) -> Path:
        return self.out_root / self.run_id


def execute(spec: RunSpec) -> dict[str, Any]:
    """Run one simulation to completion and return its summary.

    Module-level (not a closure) because ProcessPoolExecutor has to pickle it.
    """
    overrides = dict(spec.overrides) if spec.overrides is not None else SCENARIOS[spec.scenario]
    config = apply_overrides(SimConfig(seed=spec.seed), overrides)
    # Applied to the config, not the policy, so config.json records the resolver.
    config = apply_overrides(config, {"auction.resolver": auction_of(spec.policy)})
    bid_name, idle_name, commitment_name = split_policy_spec(spec.policy)
    policy = build_policy(bid_name, config)

    started = time.perf_counter()
    sim = Simulation(
        config,
        policy=policy,
        metrics=MetricsLogger(run_dir=spec.run_dir, run_id=spec.run_id),
        idle_policy=build_idle_policy(idle_name, config),
        commitment_policy=build_commitment_policy(commitment_name, config),
    )
    shock = SHOCKS.get(spec.scenario)
    if shock is not None and shock.tick < spec.ticks:
        sim.run(shock.tick)
        inject_region_priority(
            sim.state, config.tasks, shock_cells(sim, shock), shock.priority, origin="stress"
        )
        sim.run(spec.ticks - shock.tick)
    else:
        sim.run(spec.ticks)
    # Reported under the spec ("nearest+anticipate"), so a hold run keeps the
    # bare bid-policy name every earlier campaign used.
    summary = sim.metrics.finalise(sim.state, config, spec.policy)

    # Tag with the experimental condition. `summarise()` records the policy and
    # seed but knows nothing about scenarios -- that is this layer's business.
    summary["scenario"] = spec.scenario
    summary["wall_seconds"] = round(time.perf_counter() - started, 2)
    (spec.run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def is_complete(spec: RunSpec) -> bool:
    """A run counts as done only if its summary was written, not merely started."""
    return (spec.run_dir / "summary.json").is_file()


# --------------------------------------------------------------------------- #
# Config files
# --------------------------------------------------------------------------- #


def load_config_file(path: Path) -> dict[str, Any]:
    """Read a campaign definition.

    YAML if PyYAML is installed, otherwise JSON -- the harness should not fail to
    start over an optional dependency, and the schema is flat enough that JSON is
    perfectly usable.
    """
    text = path.read_text(encoding="utf-8")
    if path.suffix in {".yaml", ".yml"}:
        try:
            import yaml
        except ModuleNotFoundError:  # pragma: no cover - depends on environment
            raise SystemExit(
                f"{path.name} is YAML but PyYAML is not installed.\n"
                "Either `pip install pyyaml` or use the .json config instead."
            ) from None
        return yaml.safe_load(text)
    return json.loads(text)


def define_scenarios(definitions: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Resolve a campaign file's own scenarios into flat override dicts.

    Each entry is `name: {base: <scenario>, overrides: {...}}`. A sweep (anomaly
    rate, fleet size, ...) is a set of small perturbations of one named scenario,
    and naming each point in SCENARIOS would bury the questions those scenarios
    exist to ask. A name may not shadow a built-in one: the same name must always
    mean the same world.
    """
    resolved: dict[str, dict[str, Any]] = {}
    for name, spec in (definitions or {}).items():
        if name in SCENARIOS:
            raise SystemExit(f"defined scenario {name!r} shadows a built-in scenario")
        base = spec.get("base", "nominal")
        if base not in SCENARIOS:
            raise SystemExit(f"defined scenario {name!r}: unknown base {base!r}")
        overrides = {**SCENARIOS[base], **(spec.get("overrides") or {})}
        apply_overrides(SimConfig(), overrides)  # a typo fails now, not in a worker
        resolved[name] = overrides
    return resolved


def build_specs(
    policies: list[str],
    scenarios: list[str],
    seeds: list[int],
    ticks: int,
    out_root: Path,
    defined: dict[str, dict[str, Any]] | None = None,
) -> list[RunSpec]:
    unknown_p = []
    for spec in policies:
        try:
            split_policy_spec(spec)
        except KeyError:
            unknown_p.append(spec)
    if unknown_p:
        raise SystemExit(
            f"unknown policies: {sorted(unknown_p)}. known: {sorted(POLICIES)}, "
            f"optionally +idle in {sorted(IDLE_POLICIES)} "
            f"and/or +commitment in {sorted(COMMITMENT_POLICIES)}"
        )
    defined = defined or {}
    unknown_s = sorted(set(scenarios) - set(SCENARIOS) - set(defined))
    if unknown_s:
        known = sorted(SCENARIOS) + sorted(defined)
        raise SystemExit(f"unknown scenarios: {unknown_s}. known: {known}")

    # Scenario-major ordering so partial results are usable: an interrupted
    # campaign has every policy for the early scenarios rather than one policy
    # for all of them, and a complete scenario is already a comparison.
    return [
        RunSpec(
            policy=p,
            scenario=sc,
            seed=sd,
            ticks=ticks,
            out_root=out_root,
            overrides=tuple(sorted(defined[sc].items())) if sc in defined else None,
        )
        for sc in scenarios
        for sd in seeds
        for p in policies
    ]


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run a CAUSE experiment campaign headless.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            f"policies:  {', '.join(sorted(POLICIES))}"
            f"  (append +{'|+'.join(sorted(IDLE_POLICIES))} for idle behaviour)\n"
            f"scenarios: {', '.join(sorted(SCENARIOS))}"
        ),
    )
    parser.add_argument("--config", type=Path, help="campaign file (.yaml or .json)")
    parser.add_argument("--policies", help="comma-separated; overrides the config file")
    parser.add_argument("--scenarios", help="comma-separated; overrides the config file")
    parser.add_argument("--seeds", type=int, help="run seeds 1..N; overrides the config file")
    parser.add_argument("--ticks", type=int, help="ticks per run; overrides the config file")
    parser.add_argument("--out", type=Path, help="output root (default data/runs/<name>)")
    parser.add_argument("--jobs", type=int, default=1, help="parallel worker processes")
    parser.add_argument("--force", action="store_true", help="re-run even if results exist")
    parser.add_argument("--dry-run", action="store_true", help="list the runs and exit")
    args = parser.parse_args()

    cfg: dict[str, Any] = load_config_file(args.config) if args.config else {}

    name = cfg.get("name", "adhoc")
    policies = (
        args.policies.split(",") if args.policies else cfg.get("policies", ["fixed", "nearest"])
    )
    scenarios = (
        args.scenarios.split(",") if args.scenarios else cfg.get("scenarios", ["nominal"])
    )
    n_seeds = args.seeds if args.seeds is not None else cfg.get("seeds", 5)
    ticks = args.ticks if args.ticks is not None else cfg.get("ticks", 4000)
    seeds = list(range(1, n_seeds + 1))

    out_root = args.out or (DEFAULT_OUT / name)
    defined = define_scenarios(cfg.get("define_scenarios"))
    specs = build_specs(policies, scenarios, seeds, ticks, out_root, defined)

    todo = specs if args.force else [s for s in specs if not is_complete(s)]
    skipped = len(specs) - len(todo)

    print(f"\n  campaign  {name}")
    print(f"  policies  {', '.join(policies)}")
    print(f"  scenarios {', '.join(scenarios)}")
    print(f"  seeds     {len(seeds)}  x  {ticks} ticks")
    print(f"  runs      {len(specs)} total, {len(todo)} to run, {skipped} already done")
    print(f"  output    {out_root}")

    if args.dry_run:
        for spec in specs:
            print(f"    {'done' if is_complete(spec) else '    '}  {spec.run_id}")
        return
    if not todo:
        print("\n  nothing to do (use --force to re-run)\n")
        return

    out_root.mkdir(parents=True, exist_ok=True)
    print()
    started = time.perf_counter()
    summaries: list[dict[str, Any]] = []

    def report(done: int, summary: dict[str, Any]) -> None:
        print(
            f"  [{done:>3}/{len(todo)}]  {summary['scenario']:<13} {summary['policy']:<10}"
            f" seed {summary['seed']:<3}"
            f" done {summary['completion_rate']:.3f}"
            f"  latency {summary['mean_latency_ticks']}"
            f"  gini {summary['load_gini']:.3f}"
            f"  ({summary['wall_seconds']}s)"
        )

    if args.jobs > 1:
        with ProcessPoolExecutor(max_workers=args.jobs) as pool:
            futures = {pool.submit(execute, spec): spec for spec in todo}
            for done, future in enumerate(as_completed(futures), start=1):
                summary = future.result()
                summaries.append(summary)
                report(done, summary)
    else:
        for done, spec in enumerate(todo, start=1):
            summary = execute(spec)
            summaries.append(summary)
            report(done, summary)

    # An index of this campaign's runs, so analyze.py does not have to guess
    # which directories belong together.
    manifest = {
        "name": name,
        "policies": policies,
        "scenarios": scenarios,
        "seeds": seeds,
        "ticks": ticks,
        "runs": [s.run_id for s in specs],
    }
    (out_root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    elapsed = time.perf_counter() - started
    print(f"\n  {len(summaries)} runs in {elapsed:.1f}s -> {out_root}")
    print(f"  next: python experiments/analyze.py --runs {out_root}\n")


if __name__ == "__main__":
    main()
