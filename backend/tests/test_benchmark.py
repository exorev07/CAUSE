"""The benchmark suite stays frozen, and its scorer reads results the right way round (ADR 0022).

The hash test is the one that matters: a config default that moves any suite world must
fail here, so the benchmark cannot change under a result without anyone noticing.
"""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

import pandas as pd
import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO_ROOT / "experiments"))

from benchmark import (  # noqa: E402
    Suite,
    _defaults,
    refusal,
    same_config,
    score,
    world_hash,
)
from cause.config import SimConfig  # noqa: E402
from cause.sim import split_policy_spec  # noqa: E402


@pytest.fixture(scope="module")
def suite() -> Suite:
    return Suite.load()


def test_every_suite_world_still_hashes_to_its_frozen_value(suite: Suite) -> None:
    moved = [s for s, v in suite.scenarios.items() if world_hash(suite, s) != v["sha256"]]
    assert not moved, (
        f"config defaults changed suite v1 worlds {moved}: suite v1 is frozen (ADR 0022); "
        "revert the default or add suite_v2.yaml"
    )


def test_suite_shape(suite: Suite) -> None:
    assert len(suite.scenarios) == 37
    assert suite.seeds == tuple(range(1, 21)) and suite.ticks == 4000
    assert {v["group"] for v in suite.scenarios.values()} == set(suite.groups)
    assert suite.reference in suite.strategies
    for strategy in suite.strategies:
        assert split_policy_spec(strategy)[0] == "urgency"  # bid held fixed (ADR 0019)


def test_refusals_are_exactly_the_documented_ones(suite: Suite) -> None:
    refused = {(sc, st) for sc in suite.scenarios for st in suite.strategies
               if refusal(suite, sc, st)}
    comms = {s for s, v in suite.scenarios.items() if v["group"] == "comms"}
    assert refused == {(sc, st) for sc in comms
                       for st in ("urgency+opportunism", "urgency+cbba")}


def test_same_config_tolerates_only_fields_added_at_their_default() -> None:
    defaults = _defaults(SimConfig)
    expected = json.loads(json.dumps(asdict(SimConfig(seed=3))))
    old = json.loads(json.dumps(expected))
    del old["auction"]["bid_noise"]  # a run made before item 16 added the field
    assert same_config(old, expected, defaults)

    noisy = json.loads(json.dumps(expected))
    noisy["auction"]["bid_noise"] = 0.1
    assert not same_config(old, noisy, defaults)  # missing, but the suite wants non-default
    assert not same_config(noisy, expected, defaults)  # present and different

    extra = json.loads(json.dumps(expected))
    extra["auction"]["retired_field"] = 1
    assert not same_config(extra, expected, defaults)


def _fake_run(root: Path, scenario: str, policy: str, seed: int, response: float,
              latency: float) -> None:
    d = root / f"{scenario}__{policy}__s{seed}"
    d.mkdir(parents=True)
    (d / "summary.json").write_text(json.dumps({
        "scenario": scenario, "policy": policy, "seed": seed,
        "weighted_anomaly_response_ticks": response, "mean_latency_ticks": latency,
        "drones_grounded": 0, "reallocations_per_task": 0.0, "completion_rate": 1.0,
    }), encoding="utf-8")
    pd.DataFrame({"status": ["done", "done"], "wait_ticks": [30, 50],
                  "service_ticks": [20, 20]}).to_csv(d / "tasks.csv", index=False)


def test_score_marks_a_faster_strategy_a_win(tmp_path: Path, suite: Suite) -> None:
    tiny = Suite(name="t", title="t", ticks=10, seeds=(1, 2, 3), reference="urgency",
                 strategies=("urgency", "urgency+preempt"), groups=("regimes",),
                 scenarios={"anomaly": suite.scenarios["anomaly"]})
    for seed, cut in ((1, 0.90), (2, 0.88), (3, 0.89)):
        _fake_run(tmp_path, "anomaly", "urgency", seed, 100.0, 50.0)
        _fake_run(tmp_path, "anomaly", "urgency+preempt", seed, 100.0 * cut, 50.0 * cut)
    table = score(tiny, tmp_path, ["urgency", "urgency+preempt"]).set_index("strategy")
    row = table.loc["urgency+preempt"]
    assert row.status == "win"
    assert row.pct == pytest.approx(-11.0, abs=0.01)
    assert row.ws == pytest.approx(2.0)  # mean wait 40 over mean service 20
    assert table.loc["urgency"].status == "reference"
