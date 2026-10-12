"""Tests for the experiment harness.

The harness is what the paper's numbers come from, so the properties worth
guarding are about *validity*, not just "it runs":

  - scenario overrides land on the right config field and nothing else
  - a given seed produces the same world regardless of which policy runs in it
    (otherwise a policy comparison is really a world comparison)
  - the arbitrary baseline is reproducible despite being pseudo-random
  - aggregation and the significance test do not silently drop runs
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "experiments"))

from cause.bidding.arbitrary import ArbitraryBidPolicy, _stable_unit_hash  # noqa: E402
from cause.config import SimConfig  # noqa: E402
from cause.sim import POLICIES, Simulation, build_policy  # noqa: E402
from run_experiment import (  # noqa: E402
    SCENARIOS,
    RunSpec,
    apply_overrides,
    build_specs,
    define_scenarios,
    execute,
    is_complete,
)

# --------------------------------------------------------------------------- #
# Scenario overrides
# --------------------------------------------------------------------------- #


def test_override_applies_to_nested_field() -> None:
    config = apply_overrides(SimConfig(seed=7), {"drones.count": 5})
    assert config.drones.count == 5
    assert config.seed == 7


def test_override_leaves_every_other_field_untouched() -> None:
    """A scenario must perturb exactly what it names, or it confounds the result."""
    base = SimConfig()
    config = apply_overrides(base, {"assets.count": 110})

    changed = asdict(base)
    changed["assets"]["count"] = 110
    assert asdict(config) == changed


def test_override_handles_several_fields_in_one_section() -> None:
    config = apply_overrides(
        SimConfig(), {"drones.drain_move": 0.02, "drones.charge_rate": 0.5}
    )
    assert config.drones.drain_move == pytest.approx(0.02)
    assert config.drones.charge_rate == pytest.approx(0.5)


def test_override_rejects_unknown_field() -> None:
    """A typo in a scenario must fail loudly, not silently run the nominal case."""
    with pytest.raises(KeyError):
        apply_overrides(SimConfig(), {"drones.no_such_field": 1})
    with pytest.raises(KeyError):
        apply_overrides(SimConfig(), {"no_such_section.count": 1})


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_every_declared_scenario_builds(name: str) -> None:
    assert isinstance(apply_overrides(SimConfig(), SCENARIOS[name]), SimConfig)


# --------------------------------------------------------------------------- #
# Comparison validity
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("policy_name", sorted(POLICIES))
def test_world_is_identical_across_policies_for_one_seed(policy_name: str) -> None:
    """The headline property: policies are compared inside the same world.

    Obstacle layout, asset placement and criticality all come from the seeded
    RNG at construction time. If choosing a policy perturbed that stream, every
    cross-policy difference would be partly a difference of worlds.
    """
    config = SimConfig(seed=11)
    reference = Simulation(config, policy=build_policy("fixed", config))
    candidate = Simulation(config, policy=build_policy(policy_name, config))

    assert (reference.grid.blocked == candidate.grid.blocked).all()
    assert [a.cell for a in reference.state.assets.values()] == [
        a.cell for a in candidate.state.assets.values()
    ]
    assert [round(a.criticality, 9) for a in reference.state.assets.values()] == [
        round(a.criticality, 9) for a in candidate.state.assets.values()
    ]


def test_same_seed_same_policy_reproduces_exactly() -> None:
    config = SimConfig(seed=3)
    first = Simulation(config, policy=build_policy("fixed", config))
    first.run(200)
    second = Simulation(config, policy=build_policy("fixed", config))
    second.run(200)

    # `run_id` defaults to a wall-clock timestamp, so two runs that straddle a
    # second boundary differ on it alone. Compare the simulation outcome, which
    # is what reproducibility actually means here.
    one = first.metrics.summarise(first.state, config, "fixed")
    two = second.metrics.summarise(second.state, config, "fixed")
    one.pop("run_id")
    two.pop("run_id")
    assert one == two


# --------------------------------------------------------------------------- #
# The arbitrary baseline
# --------------------------------------------------------------------------- #


def test_arbitrary_hash_is_stable_across_processes() -> None:
    """Not Python's salted hash(): that would differ on every interpreter start."""
    out = _stable_unit_hash("d-1", "t-42")
    assert 0.0 <= out < 1.0
    assert out == _stable_unit_hash("d-1", "t-42")
    assert out != _stable_unit_hash("d-2", "t-42")


def test_arbitrary_policy_is_deterministic_per_pair() -> None:
    """BidPolicy requires determinism given a BidContext -- no RNG at score time."""
    policy = ArbitraryBidPolicy()
    config = SimConfig(seed=5)
    sim = Simulation(config, policy=policy)
    sim.run(120)

    replay = Simulation(config, policy=ArbitraryBidPolicy())
    replay.run(120)
    one = sim.metrics.summarise(sim.state, config, "arbitrary")
    two = replay.metrics.summarise(replay.state, config, "arbitrary")
    one.pop("run_id")  # a timestamp, not an outcome -- see the test above
    two.pop("run_id")
    assert one == two


def test_arbitrary_is_registered_as_a_policy() -> None:
    assert "arbitrary" in POLICIES
    assert isinstance(build_policy("arbitrary", SimConfig()), ArbitraryBidPolicy)


# --------------------------------------------------------------------------- #
# Run specs
# --------------------------------------------------------------------------- #


def test_build_specs_covers_the_full_grid() -> None:
    specs = build_specs(["fixed", "nearest"], ["nominal", "stress"], [1, 2, 3], 500, Path("x"))
    assert len(specs) == 2 * 2 * 3
    assert len({s.run_id for s in specs}) == len(specs)


def test_run_id_encodes_the_condition() -> None:
    spec = RunSpec("fixed", "stress", 7, 500, Path("x"))
    assert spec.run_id == "stress__fixed__s7"
    assert spec.run_dir == Path("x") / "stress__fixed__s7"


def test_build_specs_rejects_unknown_names() -> None:
    with pytest.raises(SystemExit):
        build_specs(["no_such_policy"], ["nominal"], [1], 10, Path("x"))
    with pytest.raises(SystemExit):
        build_specs(["fixed"], ["no_such_scenario"], [1], 10, Path("x"))


def test_campaign_files_can_define_their_own_scenarios() -> None:
    defined = define_scenarios(
        {"anomaly_rate02": {"base": "anomaly", "overrides": {"anomalies.rate": 0.02}}}
    )
    # The base scenario's overrides are kept; the new one wins where they clash.
    assert defined["anomaly_rate02"]["assets.count"] == 110
    assert defined["anomaly_rate02"]["anomalies.rate"] == 0.02
    specs = build_specs(["nearest"], ["anomaly_rate02"], [1], 10, Path("x"), defined)
    assert dict(specs[0].overrides) == defined["anomaly_rate02"]


def test_defined_scenarios_are_validated_up_front() -> None:
    with pytest.raises(SystemExit):
        define_scenarios({"nominal": {"overrides": {}}})  # shadows a built-in
    with pytest.raises(SystemExit):
        define_scenarios({"x": {"base": "no_such_base"}})
    with pytest.raises(KeyError):
        define_scenarios({"x": {"overrides": {"drones.cuont": 3}}})  # typo


def test_a_defined_scenario_runs_with_its_overrides(tmp_path: Path) -> None:
    defined = define_scenarios({"tiny_fleet": {"overrides": {"drones.count": 3}}})
    spec = build_specs(["nearest"], ["tiny_fleet"], [1], 30, tmp_path, defined)[0]
    summary = execute(spec)
    config = json.loads((spec.run_dir / "config.json").read_text(encoding="utf-8"))
    assert config["drones"]["count"] == 3
    assert summary["scenario"] == "tiny_fleet"


def test_is_complete_requires_a_finished_summary(tmp_path: Path) -> None:
    """A run killed mid-flight must be re-run, not mistaken for a finished one."""
    spec = RunSpec("fixed", "nominal", 1, 10, tmp_path)
    assert not is_complete(spec)

    spec.run_dir.mkdir(parents=True)
    (spec.run_dir / "ticks.csv").write_text("tick\n1\n", encoding="utf-8")
    assert not is_complete(spec), "partial output must not count as complete"

    (spec.run_dir / "summary.json").write_text("{}", encoding="utf-8")
    assert is_complete(spec)


# --------------------------------------------------------------------------- #
# Analysis
# --------------------------------------------------------------------------- #


def _write_run(root: Path, scenario: str, policy: str, seed: int, **metrics: float) -> None:
    run_dir = root / f"{scenario}__{policy}__s{seed}"
    run_dir.mkdir(parents=True)
    # Vary the defaults per seed: identical values across every run make
    # Welch's t-test warn about catastrophic cancellation, which is a quirk of
    # the fixture rather than anything the harness would see on real runs.
    payload = {
        "run_id": run_dir.name,
        "policy": policy,
        "scenario": scenario,
        "seed": seed,
        "ticks": 500,
        "completion_rate": 0.90 + seed * 0.002,
        "mean_latency_ticks": 50.0 + seed * 0.1,
        "load_gini": 0.05 + seed * 0.001,
        **metrics,
    }
    (run_dir / "summary.json").write_text(json.dumps(payload), encoding="utf-8")


def test_analysis_loads_and_aggregates_every_run(tmp_path: Path) -> None:
    from analyze import aggregate, load_runs

    for seed in (1, 2, 3):
        _write_run(tmp_path, "nominal", "fixed", seed, mean_latency_ticks=40.0 + seed)
        _write_run(tmp_path, "nominal", "nearest", seed, mean_latency_ticks=60.0 + seed)

    df = load_runs(tmp_path)
    assert len(df) == 6

    agg = aggregate(df)
    assert len(agg) == 2
    fixed = agg[agg["policy"] == "fixed"].iloc[0]
    assert fixed["n"] == 3
    assert fixed["mean_latency_ticks_mean"] == pytest.approx(42.0)
    assert fixed["mean_latency_ticks_ci"] > 0


def test_analysis_errors_clearly_on_an_empty_directory(tmp_path: Path) -> None:
    from analyze import load_runs

    with pytest.raises(SystemExit):
        load_runs(tmp_path)


def test_significance_detects_a_real_difference(tmp_path: Path) -> None:
    from analyze import compare, load_runs

    for seed in range(1, 6):
        _write_run(tmp_path, "nominal", "fixed", seed, mean_latency_ticks=40.0 + seed * 0.1)
        _write_run(tmp_path, "nominal", "nearest", seed, mean_latency_ticks=70.0 + seed * 0.1)

    tests = compare(load_runs(tmp_path), baseline="nearest")
    latency = tests[(tests["policy"] == "fixed") & (tests["metric"] == "mean_latency_ticks")]
    assert len(latency) == 1
    row = latency.iloc[0]
    assert row["significant_05"]
    # Lower latency is better, so a negative delta is an improvement.
    assert row["delta"] < 0
    assert row["improved"]


def test_significance_reports_no_difference_when_there_is_none(tmp_path: Path) -> None:
    from analyze import compare, load_runs

    for seed in range(1, 6):
        _write_run(tmp_path, "nominal", "fixed", seed, mean_latency_ticks=50.0 + seed * 0.1)
        _write_run(tmp_path, "nominal", "nearest", seed, mean_latency_ticks=50.0 + seed * 0.1)

    tests = compare(load_runs(tmp_path), baseline="nearest")
    latency = tests[(tests["policy"] == "fixed") & (tests["metric"] == "mean_latency_ticks")]
    assert not latency.iloc[0]["significant_05"]
