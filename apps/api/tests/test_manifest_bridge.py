from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark import experiment_manifest as b1
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import normalize_fixed_quotas
from fairtriage_api import manifest_bridge
from fairtriage_api.errors import ApiError, ApiErrorCode
from fairtriage_api.manifest_bridge import (
    GenerationRequest,
    UiExperimentRequest,
    build_validated_manifest,
    validate_ui_request,
)


def _request_data(workflow: str = "base_grid") -> dict[str, object]:
    specs = b1._load_grid_specs(workflow, None)
    policies = b1._grid_policies(workflow)
    return {
        "workflow": workflow,
        "specifications": [next(iter(specs))],
        "seeds": [0],
        "policies": [next(iter(policies))],
        "generation": {
            "mode": "probabilistic",
            "global_quotas": None,
            "per_spec_quotas": None,
        },
        "simulation": {
            "horizon": DEFAULT_HORIZON,
            "stay_minutes": None,
        },
    }


def _build(
    payload: Mapping[str, object], output: Path
) -> b1.ValidatedExperimentManifest:
    return build_validated_manifest(
        payload,
        server_output_allocation=output,
    )


def test_valid_request_maps_engine_registry_and_server_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _request_data()
    output = tmp_path / "artifacts" / "run-1"
    expected_name = payload["specifications"][0]
    expected_spec = b1._load_grid_specs("base_grid", None)[expected_name]
    original_validator = manifest_bridge.validate_experiment_manifest
    seen_documents: list[dict[str, object]] = []

    def capture(document: dict[str, object]) -> b1.ValidatedExperimentManifest:
        seen_documents.append(document)
        return original_validator(document)

    def no_scientific_execution(*_args: object, **_kwargs: object) -> None:
        pytest.fail("the manifest bridge must not execute scientific work")

    monkeypatch.setattr(manifest_bridge, "validate_experiment_manifest", capture)
    monkeypatch.setattr(subprocess, "Popen", no_scientific_execution)
    monkeypatch.setattr(subprocess, "run", no_scientific_execution)
    monkeypatch.setattr(Path, "write_text", no_scientific_execution)
    monkeypatch.setattr(Path, "mkdir", no_scientific_execution)

    validated = build_validated_manifest(
        payload,
        server_output_allocation=output,
    )

    assert isinstance(validated, b1.ValidatedExperimentManifest)
    assert validated.output == output
    assert len(seen_documents) == 1
    document = seen_documents[0]
    assert set(document) == {
        "schema",
        "schema_version",
        "workflow",
        "selected_specs",
        "seeds",
        "policies",
        "generation",
        "simulation",
        "output",
    }
    assert document["schema"] == b1.SCHEMA
    assert document["schema_version"] == b1.SCHEMA_VERSION
    assert document["workflow"] == "base_grid"
    assert document["selected_specs"] == [
        {"name": expected_name, "spec_hash": spec_hash(expected_spec)}
    ]
    assert document["seeds"] == [0]
    assert document["policies"] == [next(iter(b1._grid_policies("base_grid")))]
    assert document["generation"] == payload["generation"]
    assert document["simulation"] == payload["simulation"]
    assert document["output"] == str(output)
    assert not output.exists()


def test_fixed_quota_hash_uses_engine_normalization(tmp_path: Path) -> None:
    payload = _request_data()
    name = payload["specifications"][0]
    spec = b1._load_grid_specs("base_grid", None)[name]
    quota_names = {category.name: 3 for category in TriageCategory}
    payload["generation"] = {
        "mode": "fixed",
        "global_quotas": quota_names,
        "per_spec_quotas": None,
    }

    validated = _build(payload, tmp_path / "artifacts" / "fixed-run")
    normalized = normalize_fixed_quotas(
        spec,
        {TriageCategory[key]: count for key, count in quota_names.items()},
    )

    assert validated.generation.mode == "fixed"
    assert validated.selected_specs[0][2] == spec_hash(
        spec,
        fixed_quotas=normalized,
    )


def test_per_spec_fixed_quotas_use_each_engine_spec_hash(tmp_path: Path) -> None:
    payload = _request_data()
    specs = b1._load_grid_specs("base_grid", None)
    selected = list(specs)[:2]
    quota_names = {category.name: 3 for category in TriageCategory}
    payload["specifications"] = selected
    payload["generation"] = {
        "mode": "fixed",
        "global_quotas": None,
        "per_spec_quotas": {name: quota_names for name in selected},
    }

    validated = _build(payload, tmp_path / "artifacts" / "per-spec-run")

    assert tuple(name for name, _spec, _hash in validated.selected_specs) == tuple(
        selected
    )
    for _name, spec, derived_hash in validated.selected_specs:
        normalized = normalize_fixed_quotas(
            spec,
            {TriageCategory[key]: count for key, count in quota_names.items()},
        )
        assert derived_hash == spec_hash(spec, fixed_quotas=normalized)


def test_identical_request_and_output_produce_equivalent_manifests(
    tmp_path: Path,
) -> None:
    payload = _request_data()
    output = tmp_path / "artifacts" / "same-run"

    first = _build(payload, output)
    second = _build(payload, output)

    assert first == second


@pytest.mark.parametrize(
    "mutation",
    [
        lambda data: data.update(output=r"C:\private\results"),
        lambda data: data.update(spec_hash="client-hash"),
        lambda data: data["generation"].update(extra="unsupported"),
        lambda data: data["simulation"].update(extra="unsupported"),
        lambda data: data.update(
            specifications=[{"name": "b1_a2_w0", "spec_hash": "client"}]
        ),
    ],
)
def test_unknown_fields_paths_and_hashes_are_rejected_safely(mutation) -> None:
    payload = _request_data()
    mutation(payload)

    with pytest.raises(ApiError) as caught:
        validate_ui_request(payload)

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST
    assert "C:\\private\\results" not in str(caught.value)
    assert "client-hash" not in str(caught.value)


def test_unknown_nested_simulation_and_generation_fields_are_rejected() -> None:
    for key in ("generation", "simulation"):
        payload = _request_data()
        payload[key]["unexpected"] = True
        with pytest.raises(ApiError) as caught:
            validate_ui_request(payload)
        assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_boolean_seed_and_duplicate_choices_are_rejected() -> None:
    for field, value in (
        ("seeds", [True]),
        ("seeds", [1, 1]),
        ("specifications", ["b1_a2_w0", "b1_a2_w0"]),
        ("policies", ["greedy", "greedy"]),
    ):
        payload = _request_data()
        payload[field] = value
        with pytest.raises(ApiError) as caught:
            validate_ui_request(payload)
        assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_top_level_model_construct_instance_with_extra_is_rejected(
    tmp_path: Path,
) -> None:
    request = UiExperimentRequest.model_construct(
        **_request_data(),
        output=r"C:\private\results",
    )

    with pytest.raises(ApiError) as caught:
        build_validated_manifest(
            request,  # type: ignore[arg-type]
            server_output_allocation=tmp_path / "artifacts" / "run",
        )

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_validated_dto_instance_is_not_accepted_by_public_bridge(
    tmp_path: Path,
) -> None:
    request = validate_ui_request(_request_data())

    with pytest.raises(ApiError) as caught:
        build_validated_manifest(
            request,  # type: ignore[arg-type]
            server_output_allocation=tmp_path / "artifacts" / "run",
        )

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_nested_model_construct_instance_with_extra_is_rejected(
    tmp_path: Path,
) -> None:
    payload = _request_data()
    payload["generation"] = GenerationRequest.model_construct(
        **payload["generation"],
        output=r"C:\private\results",
    )

    with pytest.raises(ApiError) as caught:
        build_validated_manifest(
            payload,
            server_output_allocation=tmp_path / "artifacts" / "run",
        )

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_non_mapping_request_is_rejected() -> None:
    with pytest.raises(ApiError) as caught:
        validate_ui_request([("workflow", "base_grid")])  # type: ignore[arg-type]

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST


def test_mutated_validated_dto_cannot_be_used_as_a_bridge_input(tmp_path: Path) -> None:
    request = validate_ui_request(_request_data())
    object.__setattr__(request, "seeds", [True])

    with pytest.raises(ApiError) as caught:
        build_validated_manifest(
            request,  # type: ignore[arg-type]
            server_output_allocation=tmp_path / "artifacts" / "run",
        )

    assert caught.value.code is ApiErrorCode.INVALID_REQUEST


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("workflow", "unsupported-workflow"),
        ("specifications", ["not-a-registered-spec"]),
        ("specifications", [r"C:\private\scenario.json"]),
        ("policies", ["not-a-registered-policy"]),
        ("policies", ["greedy_stay"]),
    ],
)
def test_unsupported_registry_choices_fail_closed(
    tmp_path: Path,
    field: str,
    value: object,
) -> None:
    payload = _request_data()
    payload[field] = value

    with pytest.raises(ApiError) as caught:
        _build(payload, tmp_path / "artifacts" / "run")

    assert caught.value.code is ApiErrorCode.INVALID_MANIFEST


def test_invalid_seed_generation_and_simulation_values_fail_b1_validation(
    tmp_path: Path,
) -> None:
    invalid_payloads: list[dict[str, object]] = []

    negative_seed = _request_data()
    negative_seed["seeds"] = [-1]
    invalid_payloads.append(negative_seed)

    invalid_mode = _request_data()
    invalid_mode["generation"]["mode"] = "unsupported"
    invalid_payloads.append(invalid_mode)

    contradictory_generation = _request_data()
    contradictory_generation["generation"]["global_quotas"] = {
        category.name: 3 for category in TriageCategory
    }
    invalid_payloads.append(contradictory_generation)

    missing_fixed_quotas = _request_data()
    missing_fixed_quotas["generation"] = {
        "mode": "fixed",
        "global_quotas": None,
        "per_spec_quotas": None,
    }
    invalid_payloads.append(missing_fixed_quotas)

    invalid_horizon = _request_data()
    invalid_horizon["simulation"]["horizon"] = 0
    invalid_payloads.append(invalid_horizon)

    invalid_stay = _request_data()
    invalid_stay["simulation"]["stay_minutes"] = 0
    invalid_payloads.append(invalid_stay)

    for payload in invalid_payloads:
        with pytest.raises(ApiError) as caught:
            _build(payload, tmp_path / "artifacts" / "run")
        assert caught.value.code is ApiErrorCode.INVALID_MANIFEST


def test_server_output_allocation_is_required_absolute_unused_and_not_client_controlled(
    tmp_path: Path,
) -> None:
    payload = _request_data()
    invalid_outputs: tuple[object, ...] = (
        "relative-output",
        Path("relative-output"),
        tmp_path,
        Path(tmp_path.anchor),
        Path(tmp_path / ".." / "outside"),
        Path(str(tmp_path / "nul\x00output")),
    )

    for output in invalid_outputs:
        with pytest.raises(ApiError) as caught:
            build_validated_manifest(
                payload,
                server_output_allocation=output,  # type: ignore[arg-type]
            )
        assert caught.value.code is ApiErrorCode.HTTP_ERROR
        assert str(tmp_path) not in str(caught.value)


def test_bridge_does_not_create_files_or_execute_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = _request_data()
    output = tmp_path / "artifacts" / "run"

    def fail_on_side_effect(*_args: object, **_kwargs: object) -> None:
        pytest.fail("bridge must not write files or execute scientific work")

    monkeypatch.setattr(Path, "write_text", fail_on_side_effect)
    monkeypatch.setattr(Path, "mkdir", fail_on_side_effect)
    monkeypatch.setattr(subprocess, "Popen", fail_on_side_effect)
    monkeypatch.setattr(subprocess, "run", fail_on_side_effect)

    result = build_validated_manifest(
        payload,
        server_output_allocation=output,
    )

    assert result.output == output
    assert not output.exists()
