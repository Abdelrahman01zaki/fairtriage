import json
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    SCHEMA,
    SCHEMA_VERSION,
    canonical_manifest_json,
    load_experiment_manifest,
    validate_experiment_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory


def _manifest(
    tmp_path: Path,
    *,
    workflow="base_grid",
    generation=None,
    seeds=None,
    selected=None,
    simulation=None,
    output=None,
):
    if workflow == "base_grid":
        specs = grid_specs(None)
    elif workflow == "specialty_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import (
            grid_specs as specialty_specs,
        )

        specs = specialty_specs(None)
    else:
        from ai_intelligence_lab.fairtriage.benchmark.grid_repositioning import (
            grid_specs as repositioning_specs,
        )

        specs = repositioning_specs()
    selected = selected or [next(iter(specs))]
    seed_values = [0] if seeds is None else seeds
    output = tmp_path / "experiment-output" if output is None else output
    simulation = simulation or {"horizon": 1500, "stay_minutes": None}
    generation = generation or {
        "mode": "probabilistic",
        "global_quotas": None,
        "per_spec_quotas": None,
    }
    policies = {
        "base_grid": ["greedy", "greedy_fifo"],
        "specialty_grid": ["greedy", "greedy_fifo", "optimal", "optimal_fifo"],
        "repositioning_grid": ["greedy", "greedy_stay", "greedy_adaptive"],
    }[workflow]
    from ai_intelligence_lab.fairtriage.scenarios.generator import (
        normalize_fixed_quotas,
    )

    specs_with_hashes = []
    for name in selected:
        spec = specs[name]
        if generation["mode"] == "fixed":
            if generation["global_quotas"] is not None:
                parsed = {
                    TriageCategory[k]: v for k, v in generation["global_quotas"].items()
                }
                if set(parsed) != set(TriageCategory):
                    actual_hash = spec_hash(spec)
                    specs_with_hashes.append({"name": name, "spec_hash": actual_hash})
                    continue
                fixed = normalize_fixed_quotas(spec, parsed)
            else:
                quota = generation["per_spec_quotas"][name]
                parsed = {TriageCategory[k]: v for k, v in quota.items()}
                fixed = normalize_fixed_quotas(spec, parsed)
            actual_hash = spec_hash(spec, fixed_quotas=fixed)
        else:
            actual_hash = spec_hash(spec)
        specs_with_hashes.append({"name": name, "spec_hash": actual_hash})
    payload = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "workflow": workflow,
        "selected_specs": specs_with_hashes,
        "seeds": seed_values,
        "policies": policies,
        "generation": generation,
        "simulation": simulation,
        "output": str(output),
    }
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path, payload


def balanced_quotas(red=3, yellow=3, green=3, black=3):
    return {"RED": red, "YELLOW": yellow, "GREEN": green, "BLACK": black}


def test_load_valid_probabilistic_manifest_and_canonical_output(tmp_path):
    path, _payload = _manifest(tmp_path)
    manifest = load_experiment_manifest(path)
    encoded = canonical_manifest_json(manifest)
    assert json.loads(encoded)["schema"] == SCHEMA
    assert manifest.generation.mode == "probabilistic"
    assert manifest.output == tmp_path / "experiment-output"


def test_fixed_spec_hash_matches_normalized_quota_hash(tmp_path):
    name = next(iter(grid_specs()))
    spec = grid_specs()[name]
    fixed = {"RED": 3, "YELLOW": 3, "GREEN": 3, "BLACK": 3}
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": fixed,
            "per_spec_quotas": None,
        },
        selected=[name],
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    from ai_intelligence_lab.fairtriage.scenarios.generator import (
        normalize_fixed_quotas,
    )

    normalized = normalize_fixed_quotas(
        spec, {TriageCategory[k]: v for k, v in fixed.items()}
    )
    payload["selected_specs"] = [
        {
            "name": name,
            "spec_hash": spec_hash(spec, fixed_quotas=normalized),
        }
    ]
    path.write_text(json.dumps(payload), encoding="utf-8")
    manifest = load_experiment_manifest(path)
    assert manifest.selected_specs[0][2] == spec_hash(
        spec,
        fixed_quotas=manifest.generation.global_quotas,
    )


def test_probabilistic_hash_remains_legacy_hash(tmp_path):
    name = next(iter(grid_specs()))
    spec = grid_specs()[name]
    path, _ = _manifest(tmp_path, selected=[name])
    manifest = load_experiment_manifest(path)
    assert manifest.selected_specs[0][2] == spec_hash(spec)


def test_valid_global_fixed_quota_for_equal_casualty_specs(tmp_path):
    name = next(iter(grid_specs()))
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": balanced_quotas(3, 3, 3, 3),
            "per_spec_quotas": None,
        },
        selected=[name],
    )
    manifest = load_experiment_manifest(path)
    assert manifest.generation.mode == "fixed"
    assert manifest.generation.global_quotas is not None


def test_global_fixed_quota_rejects_unequal_casualty_specs(tmp_path, monkeypatch):
    from ai_intelligence_lab.fairtriage.benchmark import (
        experiment_manifest as manifest_module,
    )
    from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

    monkeypatch.setattr(
        manifest_module,
        "_load_grid_specs",
        lambda workflow, stay: {
            "eight": ScenarioSpec(casualties=8),
            "twelve": ScenarioSpec(casualties=12),
        },
    )
    eight = ScenarioSpec(casualties=8)
    twelve = ScenarioSpec(casualties=12)
    path = tmp_path / "experiment.json"
    path.write_text(
        json.dumps(
            {
                "schema": "fairtriage.experiment",
                "schema_version": 1,
                "workflow": "base_grid",
                "selected_specs": [
                    {"name": "eight", "spec_hash": spec_hash(eight)},
                    {"name": "twelve", "spec_hash": spec_hash(twelve)},
                ],
                "seeds": [0],
                "policies": ["greedy", "greedy_fifo"],
                "generation": {
                    "mode": "fixed",
                    "global_quotas": balanced_quotas(3, 3, 3, 3),
                    "per_spec_quotas": None,
                },
                "simulation": {"horizon": 1500, "stay_minutes": None},
                "output": str(tmp_path / "experiment-output"),
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="equal casualty counts"):
        manifest_module.load_experiment_manifest(path)


def test_per_spec_fixed_quotas_accept_existing_grid_specs(tmp_path):
    selected = ["b1_a2_w0", "b2_a3_w60"]
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": None,
            "per_spec_quotas": {name: balanced_quotas(3, 3, 3, 3) for name in selected},
        },
        selected=selected,
    )
    manifest = load_experiment_manifest(path)
    assert len(manifest.generation.per_spec_quotas) == 2


def test_missing_unknown_duplicate_and_ambiguous_spec_entries(tmp_path):
    selected = ["b1_a2_w0"]
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": None,
            "per_spec_quotas": {"b1_a2_w0": balanced_quotas()},
        },
        selected=selected,
    )
    payload = json.loads(path.read_text(encoding="utf-8"))

    payload["generation"]["per_spec_quotas"] = {}
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly every"):
        load_experiment_manifest(path)

    payload["generation"]["per_spec_quotas"] = {"unknown": balanced_quotas()}
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="exactly every"):
        load_experiment_manifest(path)

    duplicate_hash = payload["selected_specs"][0]["spec_hash"]
    payload["selected_specs"] = [
        {"name": "b1_a2_w0", "spec_hash": duplicate_hash},
        {"name": "b1_a2_w0", "spec_hash": duplicate_hash},
    ]
    payload["generation"]["per_spec_quotas"] = {"b1_a2_w0": balanced_quotas()}
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate identities"):
        load_experiment_manifest(path)


@pytest.mark.parametrize("bad_seed", [True, -1, 1.5])
def test_duplicate_and_invalid_seeds(tmp_path, bad_seed):
    path, payload = _manifest(tmp_path, seeds=[0, 0])
    with pytest.raises(ValueError, match="duplicate seed"):
        load_experiment_manifest(path)

    payload["seeds"] = [bad_seed]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="seed"):
        load_experiment_manifest(path)


@pytest.mark.parametrize("schema_version", [0, 2, True, "1"])
def test_invalid_schema_version_rejected(tmp_path, schema_version):
    path, payload = _manifest(tmp_path)
    payload["schema_version"] = schema_version
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="schema_version"):
        load_experiment_manifest(path)


def test_invalid_output_destination_rejected(tmp_path):
    existing = tmp_path / "existing"
    existing.mkdir()
    path, _ = _manifest(tmp_path, output=existing)
    with pytest.raises(ValueError, match="already exists"):
        load_experiment_manifest(path)


def test_fixed_and_per_spec_conflict_rejected(tmp_path):
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": balanced_quotas(),
            "per_spec_quotas": {"b1_a2_w0": balanced_quotas()},
        },
    )
    with pytest.raises(ValueError, match="cannot specify global and per-spec"):
        load_experiment_manifest(path)


@pytest.mark.parametrize(
    ("workflow", "bad_policy"),
    [
        ("base_grid", "fair_wait"),
        ("specialty_grid", "fair_wait"),
        ("repositioning_grid", "greedy_fifo"),
    ],
)
def test_unsupported_policy_fails_before_load(tmp_path, workflow, bad_policy):
    path, _ = _manifest(tmp_path, workflow=workflow)
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["policies"] = [bad_policy]
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="unknown policy names"):
        load_experiment_manifest(path)


def test_manifest_policy_names_are_canonicalized_in_grid_order(tmp_path):
    path, _ = _manifest(
        tmp_path,
        workflow="base_grid",
        selected=["b1_a2_w0"],
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["policies"] = ["greedy_fifo", "greedy"]
    path.write_text(json.dumps(payload), encoding="utf-8")
    manifest = load_experiment_manifest(path)
    assert manifest.policies == ("greedy", "greedy_fifo")


def test_invalid_fixed_quota_does_not_silent_fallback(tmp_path):
    path, _ = _manifest(
        tmp_path,
        generation={
            "mode": "fixed",
            "global_quotas": {"RED": 12},
            "per_spec_quotas": None,
        },
    )
    with pytest.raises(ValueError, match="missing supported categories"):
        load_experiment_manifest(path)


def test_in_memory_manifest_validation_matches_file_loader_without_mutation(tmp_path):
    path, payload = _manifest(tmp_path)
    original = json.loads(json.dumps(payload))

    in_memory = validate_experiment_manifest(payload)
    from_file = load_experiment_manifest(path)

    assert in_memory == from_file
    assert payload == original


def test_in_memory_manifest_validation_does_not_access_filesystem(
    tmp_path, monkeypatch
):
    _path, payload = _manifest(tmp_path)

    def reject_filesystem_access(*_args, **_kwargs):
        pytest.fail("in-memory validation must not access the filesystem")

    monkeypatch.setattr(Path, "read_text", reject_filesystem_access)
    monkeypatch.setattr(Path, "exists", reject_filesystem_access)
    monkeypatch.setattr(Path, "resolve", reject_filesystem_access)

    assert validate_experiment_manifest(payload).workflow == "base_grid"


def test_file_loader_delegates_to_shared_in_memory_validation(tmp_path, monkeypatch):
    import ai_intelligence_lab.fairtriage.benchmark.experiment_manifest as module

    path, payload = _manifest(tmp_path)
    original_validate = module.validate_experiment_manifest
    validated_documents = []

    def capture(document):
        validated_documents.append(document)
        return original_validate(document)

    monkeypatch.setattr(module, "validate_experiment_manifest", capture)

    loaded = module.load_experiment_manifest(path)

    assert loaded == original_validate(payload)
    assert validated_documents == [payload]


@pytest.mark.parametrize(
    ("location", "value"),
    [
        (("schema",), "unsupported-schema"),
        (("schema_version",), True),
        (("workflow",), "unsupported-workflow"),
        (("selected_specs", 0, "name"), "unsupported-spec"),
        (("policies",), ["unsupported-policy"]),
        (("seeds",), [True]),
        (("generation", "mode"), "unsupported-generation"),
        (("simulation", "horizon"), 0),
    ],
)
def test_in_memory_and_file_validation_reject_the_same_invalid_documents(
    tmp_path, location, value
):
    path, payload = _manifest(tmp_path)
    invalid = json.loads(json.dumps(payload))
    target = invalid
    for part in location[:-1]:
        target = target[part]
    target[location[-1]] = value
    path.write_text(json.dumps(invalid), encoding="utf-8")

    with pytest.raises(ValueError) as in_memory_error:
        validate_experiment_manifest(invalid)
    with pytest.raises(ValueError) as file_error:
        load_experiment_manifest(path)

    assert str(in_memory_error.value) == str(file_error.value)
