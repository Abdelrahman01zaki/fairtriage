import json
from types import SimpleNamespace

import pytest

from ai_intelligence_lab.algorithms.search.best_first import _require_finite_number
from ai_intelligence_lab.allocation.model import AllocationProblem, Demand, Resource
from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.environments.road_network import Junction, Road
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    _require_finite_real,
    finite_paired_differences,
    paired_differences,
)
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    RunRecord,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records
from ai_intelligence_lab.fairtriage.benchmark.triage_error_run import run as run_error
from ai_intelligence_lab.fairtriage.benchmark.triage_error_split_run import (
    run as run_split_error,
)
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import (
    _is_invalid_metric_value,
    _require_finite_real as require_uncertainty_finite,
    pair_coverage,
)
from ai_intelligence_lab.fairtriage.dispatch.routing import Route
from ai_intelligence_lab.fairtriage.domain.ambulance import Ambulance
from ai_intelligence_lab.fairtriage.domain.casualty import Casualty
from ai_intelligence_lab.fairtriage.domain.hospital import Hospital
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import HorizonWaits
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    SimulationResult,
    Transport,
)
from ai_intelligence_lab.fairtriage.simulation.state import AmbulanceStatus
from ai_intelligence_lab.workbench import api

HUGE = 10**1000


def _record(policy: str) -> RunRecord:
    return RunRecord(SCHEMA_VERSION, "s", "h", 0, policy, 0, 0, 0.0, ())


def test_finite_number_helper_handles_valid_and_invalid_values():
    assert is_finite_number(1.25)
    assert is_finite_number(0)
    assert is_finite_number(1)
    assert not is_finite_number(True)
    assert not is_finite_number(False)
    assert not is_finite_number(HUGE)


@pytest.mark.parametrize(
    "build",
    [
        lambda: _require_finite_number(HUGE, "value"),
        lambda: Demand("d", 0, arrived_at=HUGE),
        lambda: AllocationProblem(
            (Demand("d", 0),),
            (Resource("r", 1),),
            {("d", "r"): HUGE},
        ),
        lambda: Junction("j", HUGE, 0.0),
        lambda: Road("a", "b", HUGE),
        lambda: _require_finite_real(HUGE, "value"),
        lambda: RunRecord(SCHEMA_VERSION, "s", "h", 0, "p", 0, 0, HUGE, ()),
        lambda: require_uncertainty_finite(HUGE, "value"),
        lambda: Route(("a",), HUGE),
        lambda: ScenarioSpec(report_window=HUGE),
        lambda: Casualty("c", TriageCategory.RED, HUGE),
        lambda: Casualty("c", TriageCategory.RED, 0.0).waited(HUGE),
        lambda: Transport("c", TriageCategory.RED, "a", "h", HUGE, HUGE, HUGE, HUGE),
        lambda: SimulationResult((), (), None, HUGE),
        lambda: AmbulanceStatus(Ambulance("a", "j"), "j", HUGE),
    ],
    ids=[
        "search",
        "demand",
        "allocation-cost",
        "junction",
        "road",
        "comparison-metric",
        "record",
        "uncertainty",
        "route",
        "scenario-spec",
        "casualty-time",
        "casualty-waited",
        "transport",
        "simulation-result",
        "ambulance-state",
    ],
)
def test_float_validators_reject_unrepresentable_integers_as_value_error(build):
    with pytest.raises(ValueError):
        build()


def test_metric_coverage_classifies_unrepresentable_integer_and_differences_stay_strict():
    records = (_record("a"), _record("b"))
    metric = lambda _record: HUGE

    coverage = pair_coverage(records, "s", "a", "b", metric)

    assert _is_invalid_metric_value(HUGE)
    assert coverage.invalid_metric_first == 1
    assert coverage.invalid_metric_second == 1
    assert coverage.valid_metric_pairs == 0
    assert finite_paired_differences(records, "s", "a", "b", metric) is None
    with pytest.raises(ValueError, match="finite"):
        paired_differences(records, "s", "a", "b", metric)


def test_bad_jsonl_numeric_field_is_wrapped_with_line_number(tmp_path):
    path = tmp_path / "bad.jsonl"
    row = {
        "schema_version": SCHEMA_VERSION,
        "spec_name": "s",
        "spec_hash": "h",
        "seed": 0,
        "policy_name": "p",
        "served": 0,
        "unserved_total": 0,
        "end_time": HUGE,
        "categories": [],
    }
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="line 1"):
        read_records(path)


def test_large_stay_and_weight_total_are_rejected_before_running():
    scenario = generate_scenario(ScenarioSpec(), seed=0)

    with pytest.raises(ValueError, match="stay_minutes"):
        simulate(scenario, stay_minutes=HUGE)
    with pytest.raises(ValueError, match="weight total"):
        ScenarioSpec(
            category_weights=(
                (TriageCategory.RED, 1e308),
                (TriageCategory.GREEN, 1e308),
            )
        )


def test_huge_benchmark_horizon_and_error_rates_raise_value_error():
    from ai_intelligence_lab.fairtriage.benchmark.runner import run_once

    with pytest.raises(ValueError, match="horizon"):
        run_once("s", None, 0, None, horizon=HUGE)
    with pytest.raises(ValueError, match="error rate"):
        run_error((), rates=(HUGE,))
    with pytest.raises(ValueError, match="error rate"):
        run_split_error((), rates=(HUGE,))


@pytest.mark.parametrize(
    "text",
    ["{", '{"value": NaN}', '{"value": 1e999}'],
    ids=["malformed", "nonstandard-constant", "float-overflow"],
)
def test_grid_summary_bad_json_is_a_serializable_controlled_api_error(
    monkeypatch, text
):
    fake_path = SimpleNamespace(read_text=lambda encoding: text)
    monkeypatch.setattr(api, "SUMMARY_PATH", fake_path)

    status, body = api.route("/api/grid")

    assert status == 500
    assert "error" in body
    json.dumps(body, allow_nan=False)
