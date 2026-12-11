import json
import math

import pytest

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.fairtriage.benchmark import paired_run
from ai_intelligence_lab.fairtriage.benchmark.paired_run import (
    MetricObservation,
    PAIRED_RUN_SIDECAR_SCHEMA,
    PAIRED_RUN_SIDECAR_VERSION,
    paired_sidecar_dict,
    paired_sidecar_json,
    run_paired,
    write_paired_sidecar,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    to_json_dict,
)
from ai_intelligence_lab.fairtriage.benchmark.runner import (
    DEFAULT_HORIZON,
    record_simulation,
    run_once,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import from_json_dict
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec
from ai_intelligence_lab.fairtriage.simulation.repositioning import (
    RepositionContext,
    return_to_base,
)
from ai_intelligence_lab.fairtriage.transport.priority import by_urgency


_SPEC = ScenarioSpec(
    casualties=2,
    hospitals=1,
    beds_per_hospital=1,
    ambulances=1,
    junctions=2,
    extra_roads=0,
    category_weights=((TriageCategory.RED, 1.0),),
    stay_minutes=5.0,
)


def test_pair_uses_one_scenario_and_identical_non_allocator_settings(monkeypatch):
    generated = []
    calls = []
    actual_generate = paired_run.generate_scenario
    actual_simulate = paired_run.simulate
    horizon = 42.0

    def generate(spec, *, seed):
        scenario = actual_generate(spec, seed=seed)
        generated.append(scenario)
        return scenario

    def capture_simulate(scenario, **kwargs):
        calls.append((scenario, kwargs))
        return actual_simulate(scenario, **kwargs)

    monkeypatch.setattr(paired_run, "generate_scenario", generate)
    monkeypatch.setattr(paired_run, "simulate", capture_simulate)

    pair = run_paired(
        "small",
        _SPEC,
        7,
        priority=by_urgency,
        repositioning=return_to_base,
        horizon=horizon,
    )

    assert len(generated) == 1
    assert len(calls) == 2
    assert generated[0] is pair.scenario
    assert calls[0][0] is calls[1][0] is pair.scenario
    assert calls[0][1]["priority"] is calls[1][1]["priority"] is by_urgency
    assert (
        calls[0][1]["repositioning"]
        is calls[1][1]["repositioning"]
        is return_to_base
    )
    assert calls[0][1]["stay_minutes"] == calls[1][1]["stay_minutes"] == 5.0
    assert calls[0][1]["allocator"] is greedy_allocate
    assert calls[1][1]["allocator"] is not greedy_allocate
    assert calls[0][1]["allocator"] != calls[1][1]["allocator"]
    assert pair.horizon == horizon


def test_custom_stateful_callbacks_are_fresh_and_start_equivalently(monkeypatch):
    priority_instances = []
    repositioning_instances = []
    captured = []
    actual_simulate = paired_run.simulate

    class StatefulPriority:
        def __init__(self):
            self.calls = 0

        def __call__(self, _casualty):
            result = self.calls
            self.calls += 1
            return result

    class StatefulRepositioning:
        def __init__(self):
            self.calls = 0

        def __call__(self, context):
            self.calls += 1
            return context.ambulance.base

    def priority_factory():
        callback = StatefulPriority()
        priority_instances.append(callback)
        return callback, "counter-priority-v1"

    def repositioning_factory():
        callback = StatefulRepositioning()
        repositioning_instances.append(callback)
        return callback, "base-reposition-v1"

    def capture_simulate(scenario, **kwargs):
        priority_callback = kwargs["priority"]
        repositioning_callback = kwargs["repositioning"]
        if not captured:
            assert len(priority_instances) == len(repositioning_instances) == 2
            assert priority_instances[0] is not priority_instances[1]
            assert repositioning_instances[0] is not repositioning_instances[1]
            probe = scenario.incident.casualties[0]
            assert priority_instances[0](probe) == priority_instances[1](probe)
            context = RepositionContext(scenario.ambulances[0], "J1", 1)
            assert repositioning_instances[0](context) == repositioning_instances[1](
                context
            )
            assert (priority_instances[0].calls, priority_instances[1].calls) == (1, 1)
            assert (
                repositioning_instances[0].calls,
                repositioning_instances[1].calls,
            ) == (1, 1)
            assert priority_callback is priority_instances[0]
            assert repositioning_callback is repositioning_instances[0]
        else:
            assert priority_callback is priority_instances[1]
            assert repositioning_callback is repositioning_instances[1]
            assert priority_callback.calls == 1
            assert repositioning_callback.calls == 1
            assert priority_instances[0].calls > 1
            assert repositioning_instances[0].calls > 1
        captured.append(kwargs)
        return actual_simulate(scenario, **kwargs)

    monkeypatch.setattr(paired_run, "simulate", capture_simulate)

    pair = run_paired(
        "small",
        _SPEC,
        7,
        priority_factory=priority_factory,
        repositioning_factory=repositioning_factory,
    )

    assert len(captured) == 2
    assert pair.priority is priority_instances[0]
    assert pair.priority_callbacks.fair_wait is priority_instances[1]
    assert pair.repositioning is repositioning_instances[0]
    assert pair.repositioning_callbacks.fair_wait is repositioning_instances[1]
    assert pair.priority_callbacks.configuration_id == "counter-priority-v1"
    assert pair.repositioning_callbacks.configuration_id == "base-reposition-v1"
    settings = paired_sidecar_dict(pair)["shared_settings"]
    assert settings["priority_rule"]["configuration"] == {
        "status": "provided",
        "value": "counter-priority-v1",
        "reason": "caller-supplied ID; factory equivalence is caller-attested",
    }
    assert settings["repositioning_rule"]["configuration"]["value"] == (
        "base-reposition-v1"
    )


def test_custom_callbacks_without_factories_are_rejected():
    def custom_priority(_casualty):
        return 0

    with pytest.raises(ValueError, match="priority_factory"):
        run_paired("small", _SPEC, 7, priority=custom_priority)

    class CustomRepositioning:
        def __call__(self, context):
            return context.ambulance.base

    with pytest.raises(ValueError, match="repositioning_factory"):
        run_paired("small", _SPEC, 7, repositioning=CustomRepositioning())


def test_callback_factories_reject_shared_or_mismatched_instances():
    class CallableRule:
        def __call__(self, _value):
            return 0

    shared = CallableRule()
    with pytest.raises(ValueError, match="independent callback instances"):
        run_paired(
            "small",
            _SPEC,
            7,
            priority_factory=lambda: (shared, "same-config"),
        )

    configuration_ids = iter(("config-a", "config-b"))

    def mismatched_factory():
        return CallableRule(), next(configuration_ids)

    with pytest.raises(ValueError, match="different configuration_ids"):
        run_paired("small", _SPEC, 7, priority_factory=mismatched_factory)

    with pytest.raises(ValueError, match="must return a callable"):
        run_paired(
            "small",
            _SPEC,
            7,
            priority_factory=lambda: (None, "config"),
        )


def test_factory_exception_identifies_factory_and_policy_arm():
    def failing_priority_factory():
        raise RuntimeError("priority construction failed")

    with pytest.raises(ValueError, match="priority_factory.*Greedy policy arm") as error:
        run_paired("small", _SPEC, 7, priority_factory=failing_priority_factory)
    assert isinstance(error.value.__cause__, RuntimeError)

    calls = 0

    def failing_repositioning_factory():
        nonlocal calls
        calls += 1
        if calls == 1:
            return return_to_base, "return-base-v1"
        raise RuntimeError("repositioning construction failed")

    with pytest.raises(
        ValueError, match="repositioning_factory.*FairWait policy arm"
    ) as error:
        run_paired(
            "small",
            _SPEC,
            7,
            repositioning_factory=failing_repositioning_factory,
        )
    assert isinstance(error.value.__cause__, RuntimeError)


def test_callback_factories_reject_different_implementation_types():
    class PriorityRuleA:
        def __call__(self, _casualty):
            return 0

    class PriorityRuleB:
        def __call__(self, _casualty):
            return 1

    priority_calls = iter((PriorityRuleA(), PriorityRuleB()))

    with pytest.raises(ValueError, match="different callback implementations"):
        run_paired(
            "small",
            _SPEC,
            7,
            priority_factory=lambda: (next(priority_calls), "same-config"),
        )

    class RepositioningRuleA:
        def __call__(self, context):
            return context.ambulance.base

    class RepositioningRuleB:
        def __call__(self, context):
            return context.ambulance.base

    repositioning_calls = iter((RepositioningRuleA(), RepositioningRuleB()))

    with pytest.raises(ValueError, match="different callback implementations"):
        run_paired(
            "small",
            _SPEC,
            7,
            repositioning_factory=lambda: (
                next(repositioning_calls),
                "same-config",
            ),
        )


def test_pair_retains_results_and_records_without_changing_run_record_schema():
    pair = run_paired("small", _SPEC, 7)

    assert pair.greedy.result is not pair.fair_wait.result
    assert pair.greedy.record.policy_name == "greedy"
    assert pair.fair_wait.record.policy_name == "fair_wait"
    assert pair.greedy.record.horizon == pair.fair_wait.record.horizon
    assert pair.fair_wait.record == record_simulation(
        "small",
        _SPEC,
        7,
        "fair_wait",
        pair.scenario,
        pair.fair_wait.result,
        horizon=pair.horizon,
    )
    assert (
        pair.greedy.record.served + pair.greedy.record.unserved_total
        == _SPEC.casualties
    )
    assert (
        pair.fair_wait.record.served + pair.fair_wait.record.unserved_total
        == _SPEC.casualties
    )
    assert pair.greedy.record == run_once(
        "small", _SPEC, 7, Policy("greedy", greedy_allocate)
    )
    assert pair.greedy.record.schema_version == SCHEMA_VERSION
    assert from_json_dict(to_json_dict(pair.greedy.record)) == pair.greedy.record
    assert set(to_json_dict(pair.greedy.record)) == {
        "schema_version",
        "spec_name",
        "spec_hash",
        "seed",
        "policy_name",
        "served",
        "unserved_total",
        "end_time",
        "categories",
        "horizon_waits",
        "horizon",
    }


def test_runtime_and_hospital_leg_travel_use_simulation_results():
    pair = run_paired("small", _SPEC, 7)

    for run in (pair.greedy, pair.fair_wait):
        assert run.runtime_seconds.status == "measured"
        assert run.runtime_seconds.value is not None
        assert run.runtime_seconds.value >= 0
        expected_legs = {
            transport.casualty_id: transport.delivered_at - transport.picked_up_at
            for transport in run.result.transports
        }
        assert run.hospital_leg_travel_minutes.status == "measured"
        assert run.hospital_leg_travel_minutes.value == pytest.approx(
            math.fsum(expected_legs.values())
        )
        assert {
            casualty_id: observation.value
            for casualty_id, observation in run.hospital_leg_travel_by_casualty
        } == pytest.approx(expected_legs)


def test_metric_observations_keep_zero_missing_and_non_finite_distinct():
    zero = MetricObservation.from_value(0.0, missing_reason="unused")
    missing = MetricObservation.from_value(
        None, missing_reason="category_absent_from_scenario"
    )
    invalid = MetricObservation.from_value(
        float("inf"), missing_reason="unused"
    )

    assert zero.to_json_dict() == {"status": "measured", "value": 0.0, "reason": None}
    assert missing.to_json_dict() == {
        "status": "unavailable",
        "value": None,
        "reason": "category_absent_from_scenario",
    }
    assert invalid.to_json_dict() == {
        "status": "invalid",
        "value": None,
        "reason": "value_is_not_finite",
    }
    assert "Infinity" not in json.dumps(invalid.to_json_dict(), allow_nan=False)


def test_sidecar_is_versioned_canonical_json_with_missing_reasons(tmp_path):
    pair = run_paired("small", _SPEC, 7, source_revision="test-revision")
    sidecar = paired_sidecar_dict(pair)
    encoded = paired_sidecar_json(pair)

    assert sidecar["schema"] == PAIRED_RUN_SIDECAR_SCHEMA
    assert sidecar["schema_version"] == PAIRED_RUN_SIDECAR_VERSION
    assert sidecar["scenario"] == {
        "spec_name": "small",
        "spec_hash": pair.spec_hash,
        "seed": 7,
    }
    assert sidecar["provenance"]["source_revision"]["value"] == "test-revision"
    policies = sidecar["policies"]
    assert policies[0]["policy_name"] == "greedy"
    assert policies[0]["allocator"]["id"].endswith(":greedy_allocate")
    assert policies[1]["policy_name"] == "fair_wait"
    assert (
        policies[1]["allocator"]["id"]
        == "fair_wait_normalized_unmet_exposure_v1"
    )
    assert sidecar["shared_settings"]["horizon_minutes"] == 1500.0
    assert json.loads(encoded) == sidecar
    assert paired_sidecar_json(pair) == encoded

    observations = sidecar["policies"][0]["missing_metrics"]
    absent_black = [
        item
        for item in observations
        if item["category"] == TriageCategory.BLACK.name
    ]
    assert absent_black
    assert all(item["status"] == "unavailable" for item in absent_black)
    assert all(
        item["reason"] == "category_absent_from_scenario" for item in absent_black
    )

    path = tmp_path / "paired.jsonl"
    write_paired_sidecar(path, pair)
    assert path.read_text(encoding="utf-8") == encoded + "\n"
    with pytest.raises(FileExistsError):
        write_paired_sidecar(path, pair)


def test_repeated_inputs_reproduce_scenario_identity_and_records():
    first = run_paired("small", _SPEC, 19)
    second = run_paired("small", _SPEC, 19)

    assert first.spec_hash == second.spec_hash
    assert first.scenario == second.scenario
    assert first.greedy.result == second.greedy.result
    assert first.fair_wait.result == second.fair_wait.result
    assert first.greedy.record == second.greedy.record
    assert first.fair_wait.record == second.fair_wait.record
    assert paired_sidecar_dict(first)["pair_id"] == paired_sidecar_dict(second)[
        "pair_id"
    ]


def test_default_horizon_matches_existing_runner_default():
    pair = run_paired("small", _SPEC, 7)

    assert pair.horizon == DEFAULT_HORIZON


@pytest.mark.parametrize("seed", [-1, True, 1.5, "1"])
def test_invalid_seeds_are_rejected_like_run_once(seed):
    policy = Policy("greedy", greedy_allocate)

    with pytest.raises(ValueError, match="seed"):
        run_paired("small", _SPEC, seed)
    with pytest.raises(ValueError, match="seed"):
        run_once("small", _SPEC, seed, policy)


def test_fixed_quota_pair_uses_one_scenario_and_records_provenance():
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    spec = ScenarioSpec(casualties=8)

    pair = run_paired("balanced", spec, 31, fixed_quotas=quotas)

    assert pair.greedy.result is not pair.fair_wait.result
    assert pair.greedy.record.spec_hash == pair.fair_wait.record.spec_hash

    counts = {
        category: sum(
            casualty.category is category
            for casualty in pair.scenario.incident.casualties
        )
        for category in TriageCategory
    }
    assert counts == {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }

    captured = paired_sidecar_dict(pair)
    generation = captured["shared_settings"]["scenario_generation"]
    assert generation["mode"] == "fixed_quota"
    assert generation["quotas"] == {
        "RED": 2,
        "YELLOW": 2,
        "GREEN": 2,
        "BLACK": 2,
    }
    assert generation["random_streams"]["category"] == (
        "31:fixed-quota-categories"
    )


def test_fixed_quota_pair_normalizes_config_before_generation_and_provenance():
    spec = ScenarioSpec(casualties=8)
    caller = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }

    pair = run_paired("balanced", spec, 32, fixed_quotas=caller)
    caller[TriageCategory.RED] = 99

    generation = paired_sidecar_dict(pair)["shared_settings"]["scenario_generation"]
    assert generation["quotas"]["RED"] == 2
    assert pair.greedy.record.spec_hash == pair.fair_wait.record.spec_hash


def test_fixed_quota_pair_is_reproducible_and_seed_varies_scenario():
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    spec = ScenarioSpec(casualties=8)

    first = run_paired("balanced", spec, 41, fixed_quotas=quotas)
    repeated = run_paired("balanced", spec, 41, fixed_quotas=quotas)
    second = run_paired("balanced", spec, 42, fixed_quotas=quotas)

    assert first.scenario == repeated.scenario
    assert first.scenario != second.scenario


def test_fixed_quota_pair_rejects_invalid_quotas():
    spec = ScenarioSpec(casualties=8)
    invalid = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
    }

    with pytest.raises(ValueError, match="missing supported categories"):
        run_paired("balanced", spec, 7, fixed_quotas=invalid)


@pytest.mark.parametrize(
    "horizon",
    [0.0, -1.0, True, float("nan"), float("inf"), float("-inf"), "1"],
)
def test_invalid_horizons_are_rejected_like_run_once(horizon):
    policy = Policy("greedy", greedy_allocate)

    with pytest.raises(ValueError, match="horizon"):
        run_paired("small", _SPEC, 7, horizon=horizon)
    with pytest.raises(ValueError, match="horizon"):
        run_once("small", _SPEC, 7, policy, horizon=horizon)


def test_real_run_paired_writer_reader_fixed_quota_round_trip(tmp_path, monkeypatch):
    import ai_intelligence_lab.fairtriage.benchmark.paired_run as paired_run

    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    spec = ScenarioSpec(casualties=8)

    actual_generate = paired_run.generate_scenario
    actual_simulate = paired_run.simulate

    def deterministic_generate(spec_arg, seed=0):
        return actual_generate(spec_arg, seed=seed)

    same_scenarios = []

    def capture_simulate(scenario, **kwargs):
        same_scenarios.append(scenario)
        return actual_simulate(scenario, **kwargs)

    monkeypatch.setattr(paired_run, "generate_scenario", deterministic_generate)
    monkeypatch.setattr(paired_run, "simulate", capture_simulate)

    pair = run_paired("balanced", spec, 31, fixed_quotas=quotas)

    assert len(same_scenarios) == 2
    assert same_scenarios[0] is same_scenarios[1]
    assert pair.greedy.record.policy_name == "greedy"
    assert pair.fair_wait.record.policy_name == "fair_wait"
    assert pair.greedy.record.spec_hash == pair.spec_hash
    assert pair.fair_wait.record.spec_hash == pair.spec_hash

    sidecar_path = tmp_path / "paired.jsonl"
    write_paired_sidecar(sidecar_path, pair)

    decoded = json.loads(sidecar_path.read_text(encoding="utf-8"))
    assert decoded["schema"] == PAIRED_RUN_SIDECAR_SCHEMA
    assert decoded["schema_version"] == PAIRED_RUN_SIDECAR_VERSION
    assert decoded["scenario"] == {
        "spec_name": "balanced",
        "spec_hash": pair.spec_hash,
        "seed": 31,
    }
    assert decoded["shared_settings"]["scenario_generation"]["mode"] == "fixed_quota"
    assert decoded["shared_settings"]["scenario_generation"]["quotas"] == {
        "RED": 2,
        "YELLOW": 2,
        "GREEN": 2,
        "BLACK": 2,
    }
    assert decoded["policies"][0]["policy_name"] == "greedy"
    assert decoded["policies"][1]["policy_name"] == "fair_wait"
    assert decoded["policies"][0]["run_record"] == to_json_dict(pair.greedy.record)
    assert decoded["policies"][1]["run_record"] == to_json_dict(pair.fair_wait.record)
