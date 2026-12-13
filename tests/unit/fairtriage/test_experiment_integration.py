import json
from dataclasses import replace

import pytest

from ai_intelligence_lab.fairtriage.benchmark import (
    experiment as experiment_module,
)
from ai_intelligence_lab.fairtriage.benchmark import (
    grid as base_grid,
)
from ai_intelligence_lab.fairtriage.benchmark import (
    grid_repositioning,
    grid_specialty,
    runner,
)
from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    load_experiment_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.records import (
    RunRecord,
    generation_manifest,
    spec_hash,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    normalize_fixed_quotas,
)


def _small_spec(*, specialty=False):
    return ScenarioSpec(
        casualties=1,
        hospitals=1,
        beds_per_hospital=1,
        ambulances=1,
        junctions=2,
        extra_roads=0,
        report_window=0,
        category_weights=((TriageCategory.RED, 1.0),),
        special_hospitals=1 if specialty else 0,
        special_need_share=1.0 if specialty else 0.0,
    )


def _install_small_grid(monkeypatch, workflow):
    selected = "selected"
    unselected = "unselected"
    spec = _small_spec(specialty=workflow == "specialty_grid")
    other_spec = replace(spec, beds_per_hospital=2)
    specs = {selected: spec, unselected: other_spec}

    def specs_for_stay(stay_minutes=None):
        return {
            name: replace(item, stay_minutes=stay_minutes)
            for name, item in specs.items()
        }

    if workflow == "base_grid":
        monkeypatch.setattr(base_grid, "grid_specs", specs_for_stay)
    elif workflow == "specialty_grid":
        monkeypatch.setattr(grid_specialty, "grid_specs", specs_for_stay)
    else:
        monkeypatch.setattr(grid_repositioning, "grid_specs", specs_for_stay)
    return selected, unselected, spec


def _write_manifest(
    tmp_path,
    workflow,
    name,
    spec,
    policies,
    fixed_quotas=None,
    *,
    horizon=runner.DEFAULT_HORIZON,
    stay_minutes=None,
):
    manifest_spec = replace(spec, stay_minutes=stay_minutes)
    if fixed_quotas is None:
        generation = {
            "mode": "probabilistic",
            "global_quotas": None,
            "per_spec_quotas": None,
        }
        selected_hash = spec_hash(manifest_spec)
    else:
        parsed = {TriageCategory[key]: value for key, value in fixed_quotas.items()}
        normalized = normalize_fixed_quotas(manifest_spec, parsed)
        selected_hash = spec_hash(manifest_spec, fixed_quotas=normalized)
        generation = {
            "mode": "fixed",
            "global_quotas": fixed_quotas,
            "per_spec_quotas": None,
        }

    simulation = {"stay_minutes": stay_minutes}
    if horizon is not None:
        simulation["horizon"] = horizon
    manifest = {
        "schema": "fairtriage.experiment",
        "schema_version": 1,
        "workflow": workflow,
        "selected_specs": [{"name": name, "spec_hash": selected_hash}],
        "seeds": [0],
        "policies": policies,
        "generation": generation,
        "simulation": simulation,
        "output": str(tmp_path / f"{workflow}-bundle"),
    }
    path = tmp_path / f"{workflow}.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def _assert_real_records(records, *, name, spec, policies, fixed_quotas=None):
    expected_hash = spec_hash(spec, fixed_quotas=fixed_quotas)
    assert {
        (record.spec_name, record.seed, record.policy_name) for record in records
    } == {(name, 0, policy) for policy in policies}
    assert all(type(record) is RunRecord for record in records)
    assert all(record.spec_hash == expected_hash for record in records)
    assert all(record.served == spec.casualties for record in records)
    assert all(
        record.served + record.unserved_total == spec.casualties for record in records
    )
    assert all(record.categories and record.horizon_waits for record in records)


def test_base_manifest_runs_only_selected_spec_and_policy_and_writes_real_artifact(
    tmp_path, monkeypatch
):
    name, unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy_fifo"])
    loaded = load_experiment_manifest(path)

    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    _assert_real_records(records, name=name, spec=spec, policies=("greedy_fifo",))
    assert all(record.spec_name != unselected for record in records)
    assert loaded.generation.quota_for(name) is None

    experiment_module._write_bundle(loaded, (records, pairs), (str(path),))
    bundle = loaded.output
    artifact_records = read_records(bundle / "records.jsonl")
    generation = json.loads((bundle / "generation.jsonl").read_text(encoding="utf-8"))
    status = json.loads((bundle / "status.json").read_text(encoding="utf-8"))

    assert artifact_records == records
    assert {(record.spec_name, record.policy_name) for record in artifact_records} == {
        (name, "greedy_fifo")
    }
    assert generation["generation"]["mode"] == "probabilistic"
    assert generation["generation"]["quotas"] is None
    assert generation["spec_hash"] == spec_hash(spec)
    assert status["status"] == "complete"
    assert status["record_count"] == len(records)


def test_manifest_non_default_horizon_reaches_real_run_and_record(
    tmp_path, monkeypatch
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    horizon = 7.25
    path = _write_manifest(
        tmp_path, "base_grid", name, spec, ["greedy"], horizon=horizon
    )
    loaded = load_experiment_manifest(path)

    actual_simulate = runner.simulate
    simulations = []

    def observe_simulation(scenario, **kwargs):
        result = actual_simulate(scenario, **kwargs)
        simulations.append((scenario, result))
        return result

    monkeypatch.setattr(runner, "simulate", observe_simulation)
    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    assert len(simulations) == 1
    record = records[0]
    scenario, result = simulations[0]
    assert record.horizon == horizon
    assert record.horizon_waits == runner.horizon_fairness(
        scenario.incident, result, horizon
    )


def test_manifest_without_horizon_uses_legacy_default_in_real_execution(
    tmp_path, monkeypatch
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy"], horizon=None)
    loaded = load_experiment_manifest(path)

    assert loaded.horizon == runner.DEFAULT_HORIZON
    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    assert len(records) == 1
    assert records[0].horizon == runner.DEFAULT_HORIZON


@pytest.mark.parametrize("stay_minutes", [None, 13.0], ids=["omitted", "configured"])
def test_repositioning_stay_duration_reaches_real_simulation(
    tmp_path, monkeypatch, stay_minutes
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "repositioning_grid")
    path = _write_manifest(
        tmp_path,
        "repositioning_grid",
        name,
        spec,
        ["greedy_stay"],
        stay_minutes=stay_minutes,
    )
    loaded = load_experiment_manifest(path)
    selected_spec = loaded.selected_specs[0][1]
    assert selected_spec.stay_minutes == stay_minutes

    actual_simulate = runner.simulate
    simulations = []

    def observe_simulation(scenario, **kwargs):
        result = actual_simulate(scenario, **kwargs)
        simulations.append((scenario, result, kwargs["stay_minutes"]))
        return result

    monkeypatch.setattr(runner, "simulate", observe_simulation)
    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    assert len(records) == 1
    _scenario, result, executed_stay = simulations[0]
    assert executed_stay == stay_minutes
    assert result.end_time == pytest.approx(
        result.transports[0].delivered_at + (stay_minutes or 0.0)
    )
    assert records[0].end_time == result.end_time


def test_specialty_manifest_runs_only_selected_spec_and_policies(tmp_path, monkeypatch):
    name, unselected, spec = _install_small_grid(monkeypatch, "specialty_grid")
    path = _write_manifest(
        tmp_path, "specialty_grid", name, spec, ["optimal", "greedy"]
    )
    loaded = load_experiment_manifest(path)

    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    _assert_real_records(records, name=name, spec=spec, policies=("greedy", "optimal"))
    assert all(record.spec_name != unselected for record in records)


def test_repositioning_manifest_runs_selected_policies_through_repositioning_grid(
    tmp_path, monkeypatch
):
    name, unselected, spec = _install_small_grid(monkeypatch, "repositioning_grid")
    path = _write_manifest(
        tmp_path,
        "repositioning_grid",
        name,
        spec,
        ["greedy_adaptive", "greedy"],
    )
    loaded = load_experiment_manifest(path)

    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    _assert_real_records(
        records, name=name, spec=spec, policies=("greedy", "greedy_adaptive")
    )
    assert all(record.spec_name != unselected for record in records)


def test_fixed_quota_manifest_creates_quota_sensitive_real_records_and_artifact(
    tmp_path, monkeypatch
):
    name, unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    configured = {"RED": 1, "YELLOW": 0, "GREEN": 0, "BLACK": 0}
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy"], configured)
    loaded = load_experiment_manifest(path)
    expected_config = normalize_fixed_quotas(
        spec, {TriageCategory[key]: count for key, count in configured.items()}
    )

    assert isinstance(loaded.generation.global_quotas, FixedQuotaConfig)
    assert loaded.generation.global_quotas == expected_config
    assert loaded.generation.global_quotas.as_dict() == configured

    records, pairs = experiment_module._dispatch(loaded, (str(path),))
    _assert_real_records(
        records,
        name=name,
        spec=spec,
        policies=("greedy",),
        fixed_quotas=expected_config,
    )
    assert pairs == ()
    assert all(record.spec_name != unselected for record in records)

    record = records[0]
    recorded_counts = {
        item.category.name: item.transported + item.unserved
        for item in record.categories
    }
    actual_counts = {
        category.name: recorded_counts.get(category.name, 0)
        for category in TriageCategory
    }
    assert actual_counts == configured
    assert record.spec_hash == loaded.selected_specs[0][2]
    assert record.spec_hash == spec_hash(spec, fixed_quotas=expected_config)
    assert record.spec_hash != spec_hash(spec)

    experiment_module._write_bundle(loaded, (records, pairs), (str(path),))
    bundle = loaded.output
    artifact_records = read_records(bundle / "records.jsonl")
    generation = json.loads((bundle / "generation.jsonl").read_text(encoding="utf-8"))
    assert artifact_records == records
    assert generation["spec_hash"] == record.spec_hash
    assert generation["generation"]["mode"] == "fixed_quota"
    assert generation["generation"]["quotas"] == configured
    assert generation["generation"]["random_streams"]["category"] == (
        "0:fixed-quota-categories"
    )
    status = json.loads((bundle / "status.json").read_text(encoding="utf-8"))
    assert status["status"] == "complete"
    assert status["record_count"] == 1

    # The standalone provenance helper agrees with the manifest-backed artifact.
    assert generation == generation_manifest(
        name, spec, 0, fixed_quotas=expected_config
    )


def test_failed_artifact_write_after_real_execution_publishes_no_completion(
    tmp_path, monkeypatch
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy"])
    loaded = load_experiment_manifest(path)
    records, pairs = experiment_module._dispatch(loaded, (str(path),))
    _assert_real_records(records, name=name, spec=spec, policies=("greedy",))

    actual_write_records = experiment_module.write_records

    def write_then_fail(records_path, records_to_write):
        actual_write_records(records_path, records_to_write)
        raise OSError("artifact storage failed after writing records")

    monkeypatch.setattr(experiment_module, "write_records", write_then_fail)
    try:
        experiment_module._write_bundle(loaded, (records, pairs), (str(path),))
    except OSError as error:
        assert str(error) == "artifact storage failed after writing records"
    else:
        raise AssertionError("the injected artifact failure should propagate")

    staging = tmp_path / f".{loaded.output.name}.tmp"
    assert not loaded.output.exists()
    assert staging.is_dir()
    assert (staging / "experiment.json").is_file()
    assert (staging / "generation.jsonl").is_file()
    assert (staging / "records.jsonl").is_file()
    assert not (staging / "status.json").exists()


def test_simulation_failure_after_real_run_publishes_no_completed_artifact(
    tmp_path, monkeypatch
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy"])
    actual_simulate = runner.simulate
    completed_simulations = []

    def simulate_then_fail(scenario, **kwargs):
        result = actual_simulate(scenario, **kwargs)
        completed_simulations.append(result)
        raise RuntimeError("injected failure after real simulation")

    monkeypatch.setattr(runner, "simulate", simulate_then_fail)
    with pytest.raises(RuntimeError, match="injected failure after real simulation"):
        experiment_module.main([str(path)])

    assert len(completed_simulations) == 1
    assert not (tmp_path / "base_grid-bundle").exists()
    assert not (tmp_path / ".base_grid-bundle.tmp").exists()


def test_invalid_manifest_and_existing_output_do_not_generate_or_simulate(
    tmp_path, monkeypatch, capsys
):
    name, _unselected, spec = _install_small_grid(monkeypatch, "base_grid")
    dispatch_calls = []
    generation_calls = []
    simulation_calls = []

    def unexpected_dispatch(*args, **kwargs):
        dispatch_calls.append((args, kwargs))
        raise AssertionError("preflight rejection must precede dispatch")

    def unexpected_generation(*args, **kwargs):
        generation_calls.append((args, kwargs))
        raise AssertionError("preflight rejection must precede scenario generation")

    def unexpected_simulation(*args, **kwargs):
        simulation_calls.append((args, kwargs))
        raise AssertionError("preflight rejection must precede simulation")

    monkeypatch.setattr(experiment_module, "_dispatch", unexpected_dispatch)
    monkeypatch.setattr(
        runner, "generate_scenario_for_experiment", unexpected_generation
    )
    monkeypatch.setattr(runner, "simulate", unexpected_simulation)

    invalid_path = tmp_path / "invalid.json"
    invalid_path.write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
    assert experiment_module.main([str(invalid_path)]) == 2
    capsys.readouterr()

    existing_output = tmp_path / "existing-output"
    existing_output.mkdir()
    path = _write_manifest(tmp_path, "base_grid", name, spec, ["greedy"])
    manifest_data = json.loads(path.read_text(encoding="utf-8"))
    manifest_data["output"] = str(existing_output)
    path.write_text(json.dumps(manifest_data), encoding="utf-8")
    assert experiment_module.main([str(path)]) == 2
    capsys.readouterr()

    assert dispatch_calls == []
    assert generation_calls == []
    assert simulation_calls == []
