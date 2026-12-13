from __future__ import annotations

import errno
import hashlib
import inspect
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

import ai_intelligence_lab.fairtriage.benchmark.grid as grid
import fairtriage_api.evidence as evidence
from fairtriage_api.coordinator import Coordinator
from fairtriage_api.main import _create_app_with_evidence_registry, create_app
from fairtriage_api.settings import ApiSettings

EVIDENCE_ID = "defense-defense-2026"
TEST_VALIDATOR_SHA256 = hashlib.sha256(b"test-validator").hexdigest()
EVIDENCE_RELATIVE_FILES = (
    Path("experiment.json"),
    Path("paired-summary.txt"),
    Path("bundle/experiment.json"),
    Path("bundle/generation.jsonl"),
    Path("bundle/records.jsonl"),
    Path("bundle/status.json"),
)


def _test_profile_and_registration(destination: Path):
    destination.mkdir()

    manifest = {
        "schema": "fairtriage.experiment",
        "schema_version": 1,
        "workflow": "base_grid",
        "selected_specs": [
            {
                "name": "b1_a2_w0",
                "spec_hash": "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111",
            }
        ],
        "seeds": list(range(100)),
        "policies": ["greedy", "greedy_fifo"],
        "generation": {
            "mode": "probabilistic",
            "global_quotas": None,
            "per_spec_quotas": None,
        },
        "simulation": {"horizon": 1500.0, "stay_minutes": None},
        "output": "test-evidence/bundle",
    }

    generation_lines = []
    records = []
    unavailable_seeds = {23, 47, 71, 95}
    for seed in range(100):
        generation_lines.append(
            json.dumps(
                {
                    "schema": "fairtriage.generation-manifest",
                    "schema_version": 1,
                    "spec_name": "b1_a2_w0",
                    "spec_hash": "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111",
                    "seed": seed,
                    "generation": {
                        "mode": "probabilistic",
                        "quotas": None,
                        "random_streams": {"main": str(seed), "needs": f"{seed}:needs"},
                        "generator": "ai_intelligence_lab.fairtriage.scenarios.generator",
                    },
                },
                sort_keys=True,
                separators=(",", ":"),
            )
        )

        for policy in ("greedy", "greedy_fifo"):
            categories = []
            horizon_waits = []
            category_names = (
                ("YELLOW", "GREEN", "BLACK")
                if seed in unavailable_seeds
                else ("RED", "YELLOW", "GREEN", "BLACK")
            )
            for category in category_names:
                categories.append(
                    {
                        "category": category,
                        "transported": 1,
                        "unserved": 0,
                        "mean_wait": 10.0,
                        "median_wait": 10.0,
                        "worst_wait": 10.0,
                        "gini": 0.0,
                        "mean_to_hospital": 5.0,
                        "worst_to_hospital": 5.0,
                    }
                )
                horizon_waits.append(
                    {
                        "category": category,
                        "count": 1,
                        "mean_wait": 10.0,
                        "gini": None,
                    }
                )
            records.append(
                {
                    "schema_version": 1,
                    "spec_name": "b1_a2_w0",
                    "spec_hash": "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111",
                    "seed": seed,
                    "policy_name": policy,
                    "served": len(category_names),
                    "unserved_total": 12 - len(category_names),
                    "end_time": 100.0,
                    "categories": categories,
                    "horizon_waits": horizon_waits,
                    "horizon": 1500.0,
                }
            )

    canonical_bundle_manifest = json.dumps(
        {
            **manifest,
            "output": "test-evidence/bundle",
        },
        sort_keys=True,
        separators=(",", ":"),
    )

    files = {
        Path("experiment.json"): (
            json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n"
        ).encode("utf-8"),
        Path("paired-summary.txt"): (
            "cell | n mean low high share_pos share_neg\n"
            "b1_a2_w0 | insufficient_pairs | expected 100 valid 96\n"
        ).encode("utf-16-le"),
        Path("bundle/experiment.json"): (canonical_bundle_manifest + "\n").encode(
            "utf-8"
        ),
        Path("bundle/generation.jsonl"): ("\n".join(generation_lines) + "\n").encode(
            "utf-8"
        ),
        Path("bundle/records.jsonl"): (
            "\n".join(
                json.dumps(
                    record, sort_keys=True, separators=(",", ":"), allow_nan=False
                )
                for record in records
            )
            + "\n"
        ).encode("utf-8"),
        Path("bundle/status.json"): (
            json.dumps(
                {
                    "status": "complete",
                    "git_revision": "test-revision",
                    "python_version": "3.13.12",
                    "platform": "test-platform",
                    "invocation": ["python", "-m", "test-fixture"],
                    "record_count": 200,
                },
                sort_keys=True,
                separators=(",", ":"),
            )
            + "\n"
        ).encode("utf-8"),
    }

    for relative, data in files.items():
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    manifest_bytes = files[Path("experiment.json")]
    records_bytes = files[Path("bundle/records.jsonl")]
    filespec = evidence._EvidenceFiles(
        manifest=Path("experiment.json"),
        bundle_manifest=Path("bundle/experiment.json"),
        generation=Path("bundle/generation.jsonl"),
        records=Path("bundle/records.jsonl"),
        status=Path("bundle/status.json"),
        paired_summary=Path("paired-summary.txt"),
    )
    profile = evidence.EvidenceProfile(
        evidence_id="defense-defense-2026",
        files=filespec,
        expected_manifest_sha256=hashlib.sha256(manifest_bytes).hexdigest(),
        expected_records_sha256=hashlib.sha256(records_bytes).hexdigest(),
        repository_revision="test-revision",
        validator_source_sha256=TEST_VALIDATOR_SHA256,
        worktree_qualification="test-only synthetic fixture; not a clean-checkout run",
        specification_name="b1_a2_w0",
        specification_sha256="f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111",
        policy_order=("greedy", "greedy_fifo"),
        seeds=tuple(range(100)),
        record_count=200,
        output_path="test-evidence/bundle",
        red_valid_pair_count=96,
        red_missing_pair_count=4,
        expected_total_wait_line=None,
    )
    registration = evidence._EvidenceRegistration(
        files=filespec,
        expected_manifest_sha256=profile.expected_manifest_sha256,
        expected_records_sha256=profile.expected_records_sha256,
        repository_revision=profile.repository_revision,
        validator_source_sha256=profile.validator_source_sha256,
        worktree_qualification=profile.worktree_qualification,
        profile=profile,
    )
    return destination, profile, registration


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_symlink_or_skip(
    link: Path, target: Path, *, target_is_directory: bool = False
) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except OSError as error:
        unsupported_errnos = {
            errno.EACCES,
            errno.EPERM,
            getattr(errno, "ENOSYS", -1),
            getattr(errno, "ENOTSUP", -1),
            getattr(errno, "EOPNOTSUPP", -1),
        }
        if error.errno in unsupported_errnos or getattr(error, "winerror", None) in {
            5,
            1314,
        }:
            pytest.skip(f"operating system cannot create this symlink: {error}")
        raise


def _unavailable(response) -> None:
    assert response.status_code == 503
    assert response.json() == {
        "evidence_id": EVIDENCE_ID,
        "status": "unavailable",
        "code": "evidence_unavailable",
        "message": "The completed evidence is unavailable.",
    }


def _client(
    root: Path,
    profile=None,
    registration=None,
) -> TestClient:
    registry = None
    if profile is not None and registration is not None:
        registry = {profile.evidence_id: registration}
    return TestClient(
        _create_app_with_evidence_registry(
            ApiSettings(evidence_root=root),
            evidence_registry=registry,
        )
        if registry is not None
        else create_app(ApiSettings(evidence_root=root)),
        base_url="http://127.0.0.1",
    )


def test_fixed_evidence_projection_is_exact_and_read_only(monkeypatch, tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    source_hashes = {
        relative: _digest(fixture_root / relative)
        for relative in EVIDENCE_RELATIVE_FILES
    }
    fixture_hashes = {
        relative: _digest(fixture_root / relative)
        for relative in EVIDENCE_RELATIVE_FILES
    }

    def forbidden(*_args, **_kwargs):
        raise AssertionError("evidence projection must not execute work or write files")

    monkeypatch.setattr(grid, "run_grid", forbidden)
    monkeypatch.setattr(Coordinator, "start", forbidden)
    monkeypatch.setattr(Coordinator, "stop", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "complete"
    assert payload["experiment"] == {
        "evidence_id": "defense-defense-2026",
        "workflow": "base_grid",
        "specification_name": "b1_a2_w0",
        "specification_sha256": (
            "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111"
        ),
        "selected_policies": ["greedy", "greedy_fifo"],
        "seed_count": 100,
        "completed_record_count": 200,
        "completion_status": "complete",
    }
    assert payload["provenance"]["repository_revision"] == "test-revision"
    assert payload["provenance"]["manifest_sha256"] == _digest(
        fixture_root / "experiment.json"
    )
    assert payload["provenance"]["records_sha256"] == _digest(
        fixture_root / "bundle" / "records.jsonl"
    )
    assert (
        payload["provenance"]["experiment_time_validator_sha256"]
        == TEST_VALIDATOR_SHA256
    )
    assert payload["provenance"]["worktree_qualification"] == "modified_worktree"
    assert (
        "not a clean-checkout run"
        in payload["provenance"]["worktree_qualification_note"]
    )

    red = payload["red_served"]
    assert red["metric_id"] == "red_served"
    assert red["state"] == "insufficient_pairs"
    assert red["valid_pair_count"] == 96
    assert red["expected_pair_count"] == 100
    assert red["minimum_valid_pair_count"] == 100
    assert red["estimate"] is None
    assert red["confidence_interval"] is None
    assert "Missing RED observations remain unavailable" in red["explanation"]

    total = payload["total_wait"]
    assert total["metric_id"] == "total_wait"
    assert total["state"] == "exploratory"
    assert total["valid_pair_count"] == 100
    assert total["expected_pair_count"] == 100
    assert total["minimum_valid_pair_count"] == 100
    assert total["policy_order"] == ["greedy", "greedy_fifo"]
    assert total["sign_convention"] == "greedy - greedy_fifo"
    assert total["mean_difference"] == "0.000"
    assert total["interval_lower"] == "0.000"
    assert total["interval_upper"] == "0.000"
    assert total["positive_difference_share"] == "0.000"
    assert total["negative_difference_share"] == "0.000"
    assert total["method"] == {
        "method": "percentile bootstrap of the mean paired difference",
        "confidence_level": 0.95,
        "resample_count": 2000,
        "deterministic_seed": 0,
    }
    assert "not confirmatory" in total["warning"]
    assert payload["scope"]["synthetic"] is True
    assert payload["scope"]["scenario_type"] == "simultaneous_arrival_stress"
    assert payload["scope"]["clinical_validation"] is False
    assert payload["scope"]["real_world_effectiveness"] is False
    assert payload["scope"]["policy_superiority_conclusion"] is False

    assert str(fixture_root) not in response.text
    assert "C:\\" not in response.text
    assert all(
        _digest(fixture_root / relative) == digest
        for relative, digest in source_hashes.items()
    )
    assert all(
        _digest(fixture_root / relative) == digest
        for relative, digest in fixture_hashes.items()
    )


def test_records_are_hashed_and_parsed_from_one_byte_snapshot(monkeypatch, tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    snapshot = records_path.read_bytes()
    original_reader = evidence.read_records_bytes
    original_fixed_file_reader = evidence._read_fixed_file
    original_path_open = Path.open
    records_file_reads = 0

    def count_records_file_read(root, relative):
        nonlocal records_file_reads
        if relative == Path("bundle/records.jsonl"):
            records_file_reads += 1
        return original_fixed_file_reader(root, relative)

    def reject_records_path_reopen(path, *args, **kwargs):
        if path == records_path:
            raise AssertionError("records path must not be reopened during parsing")
        return original_path_open(path, *args, **kwargs)

    def parse_snapshot(data, *, source):
        assert data == snapshot
        descriptor = os.open(records_path, os.O_WRONLY | os.O_TRUNC)
        try:
            os.write(descriptor, b"changed after the byte snapshot")
        finally:
            os.close(descriptor)
        return original_reader(data, source=source)

    monkeypatch.setattr(Path, "open", reject_records_path_reopen)
    monkeypatch.setattr(evidence, "_read_fixed_file", count_records_file_read)
    monkeypatch.setattr(evidence, "read_records_bytes", parse_snapshot)

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    assert response.status_code == 200
    assert records_file_reads == 1
    assert (
        response.json()["provenance"]["records_sha256"]
        == hashlib.sha256(snapshot).hexdigest()
    )
    assert records_path.stat().st_size != len(snapshot)


def test_unavailable_red_pairs_omit_red_from_both_records_and_stay_undefined(
    tmp_path,
):
    fixture_root, _profile, _registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records = evidence.read_records_bytes(
        (fixture_root / "bundle" / "records.jsonl").read_bytes()
    )
    metric = evidence.metric_by_name("red_served")

    unavailable_seeds = set()
    for seed in evidence.EXPECTED_SEEDS:
        seed_records = tuple(record for record in records if record.seed == seed)
        assert len(seed_records) == len(evidence.POLICY_ORDER)
        absent_from_both = all(
            not any(category.category.name == "RED" for category in record.categories)
            for record in seed_records
        )
        values = evidence.paired_values(
            seed_records,
            evidence.SPECIFICATION_NAME,
            evidence.POLICY_ORDER[0],
            evidence.POLICY_ORDER[1],
            metric,
        )
        if absent_from_both:
            assert values == [(None, None)]
            unavailable_seeds.add(seed)
        else:
            assert values != [(None, None)]

    assert len(unavailable_seeds) == 4
    all_values = evidence.paired_values(
        records,
        evidence.SPECIFICATION_NAME,
        evidence.POLICY_ORDER[0],
        evidence.POLICY_ORDER[1],
        metric,
    )
    assert sum(left is None and right is None for left, right in all_values) == 4


def test_openapi_documents_the_fixed_read_only_evidence_route():
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        response = client.get("/openapi.json")

    assert response.status_code == 200
    schema = response.json()
    assert "/health" in schema["paths"]
    operation = schema["paths"]["/evidence/{evidence_id}"]["get"]
    assert operation["parameters"][0]["name"] == "evidence_id"
    assert "200" in operation["responses"]
    assert "503" in operation["responses"]


def test_unknown_identifier_and_client_path_are_not_used(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    with _client(fixture_root, profile, registration) as client:
        unknown = client.get("/evidence/not-the-defense-id")
        traversal = client.get("/evidence/%2E%2E%2Foutside")
        supplied_path = client.get(
            f"/evidence/{EVIDENCE_ID}",
            params={"path": str(tmp_path / "outside.json")},
        )

    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "unknown_artifact"
    assert traversal.status_code in {404, 405}
    assert str(tmp_path) not in unknown.text + traversal.text + supplied_path.text
    assert supplied_path.status_code == 200
    assert supplied_path.json()["experiment"]["evidence_id"] == EVIDENCE_ID


def test_missing_evidence_returns_controlled_unavailable(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    (fixture_root / "bundle" / "status.json").unlink()

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(tmp_path) not in response.text


def test_incomplete_bundle_returns_controlled_unavailable(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    (fixture_root / "bundle" / "generation.jsonl").unlink()

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)


def test_manifest_digest_mismatch_returns_controlled_unavailable(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    manifest_path = fixture_root / "experiment.json"
    manifest_path.write_bytes(manifest_path.read_bytes() + b" ")

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(fixture_root) not in response.text


def test_records_digest_mismatch_returns_controlled_unavailable(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    records_path.write_bytes(records_path.read_bytes() + b"\n")

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(fixture_root) not in response.text


def test_corrupt_jsonl_returns_controlled_unavailable_after_digest_check(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    expected_records_sha256 = registration.expected_records_sha256
    corrupt_bytes = b'{"categories": [\n'
    records_path.write_bytes(corrupt_bytes)

    assert registration.expected_records_sha256 == expected_records_sha256
    assert _digest(records_path) != expected_records_sha256
    app = _create_app_with_evidence_registry(
        ApiSettings(evidence_root=fixture_root),
        evidence_registry={profile.evidence_id: registration},
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(fixture_root) not in response.text


def test_resolved_symlink_escape_is_rejected(monkeypatch, tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    outside = tmp_path / "outside-records.jsonl"
    original_resolve = Path.resolve

    def resolve_with_escape(path: Path, strict: bool = False) -> Path:
        if path == records_path:
            return outside
        return original_resolve(path, strict=strict)

    monkeypatch.setattr(Path, "resolve", resolve_with_escape)
    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(tmp_path) not in response.text


def test_actual_symlinked_evidence_file_is_rejected(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    outside_path = tmp_path / "outside-records.jsonl"
    outside_path.write_bytes(records_path.read_bytes())
    records_path.unlink()
    _create_symlink_or_skip(records_path, outside_path)

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)


def test_actual_symlinked_evidence_parent_directory_is_rejected(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    bundle_path = fixture_root / "bundle"
    outside_path = tmp_path / "outside-bundle"
    bundle_path.rename(outside_path)
    _create_symlink_or_skip(bundle_path, outside_path, target_is_directory=True)

    with _client(fixture_root, profile, registration) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)


def test_valid_generic_profile_is_accepted(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    app = _create_app_with_evidence_registry(
        ApiSettings(evidence_root=fixture_root),
        evidence_registry={profile.evidence_id: registration},
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{profile.evidence_id}")
    assert response.status_code == 200


def test_altered_generic_manifest_is_rejected(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    manifest_path = fixture_root / "experiment.json"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8") + " ", encoding="utf-8"
    )
    app = _create_app_with_evidence_registry(
        ApiSettings(evidence_root=fixture_root),
        evidence_registry={profile.evidence_id: registration},
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{profile.evidence_id}")
    assert response.status_code == 503


def test_altered_generic_records_are_rejected(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    records_path.write_bytes(records_path.read_bytes() + b"\n")
    app = _create_app_with_evidence_registry(
        ApiSettings(evidence_root=fixture_root),
        evidence_registry={profile.evidence_id: registration},
    )
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{profile.evidence_id}")
    assert response.status_code == 503


def test_registry_key_profile_id_mismatch_is_rejected_clean(tmp_path):
    fixture_root, _profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    with pytest.raises(ValueError, match="key and profile ID"):
        _create_app_with_evidence_registry(
            ApiSettings(evidence_root=fixture_root),
            evidence_registry={"wrong-id": registration},
        )


def test_exact_profileless_baseline_registration_is_accepted() -> None:
    baseline = evidence._EVIDENCE_REGISTRY[EVIDENCE_ID]

    validated = evidence._validate_evidence_registry({EVIDENCE_ID: baseline})

    assert validated[EVIDENCE_ID] is baseline
    _create_app_with_evidence_registry(
        ApiSettings(),
        evidence_registry={EVIDENCE_ID: baseline},
    )


def test_different_profileless_registration_is_rejected() -> None:
    baseline = evidence._EVIDENCE_REGISTRY[EVIDENCE_ID]
    different_registration = replace(
        baseline,
        expected_records_sha256="0" * 64,
    )

    with pytest.raises(ValueError, match="approved baseline"):
        _create_app_with_evidence_registry(
            ApiSettings(),
            evidence_registry={EVIDENCE_ID: different_registration},
        )


def test_profileless_baseline_registration_under_different_key_is_rejected() -> None:
    baseline = evidence._EVIDENCE_REGISTRY[EVIDENCE_ID]

    with pytest.raises(ValueError, match="baseline ID"):
        _create_app_with_evidence_registry(
            ApiSettings(),
            evidence_registry={"other-id": baseline},
        )


@pytest.mark.parametrize(
    ("invalid_field", "message"),
    [
        ("seeds", "profile seeds"),
        ("policy_order", "profile policy order"),
        ("policy_value", "profile policy order"),
        ("record_count", "profile record count"),
        ("output_path", "profile output path"),
    ],
)
def test_malformed_profile_fields_are_rejected_before_router_construction(
    tmp_path: Path,
    invalid_field: str,
    message: str,
) -> None:
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    invalid_profiles: dict[str, evidence.EvidenceProfile] = {
        "seeds": replace(
            profile,
            seeds=cast(tuple[int, ...], list(range(100))),
        ),
        "policy_order": replace(
            profile,
            policy_order=cast(tuple[str, str], ["greedy", "greedy_fifo"]),
        ),
        "policy_value": replace(
            profile,
            policy_order=("unapproved", "greedy_fifo"),
        ),
        "record_count": replace(profile, record_count=199),
        "output_path": replace(profile, output_path="../outside/bundle"),
    }
    invalid_registration = replace(
        registration,
        profile=invalid_profiles[invalid_field],
    )

    with pytest.raises(ValueError, match=message):
        _create_app_with_evidence_registry(
            ApiSettings(evidence_root=fixture_root),
            evidence_registry={profile.evidence_id: invalid_registration},
        )


def test_registration_cannot_override_profile_trusted_records_hash(
    tmp_path: Path,
) -> None:
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )
    records_path = fixture_root / "bundle" / "records.jsonl"
    records_path.write_bytes(records_path.read_bytes() + b" ")
    bundle_derived_registration = replace(
        registration,
        expected_records_sha256=_digest(records_path),
    )

    with pytest.raises(ValueError, match="records hash registration is inconsistent"):
        _create_app_with_evidence_registry(
            ApiSettings(evidence_root=fixture_root),
            evidence_registry={profile.evidence_id: bundle_derived_registration},
        )


def test_production_app_uses_baseline_not_injected_test_profile(tmp_path):
    fixture_root, profile, registration = _test_profile_and_registration(
        tmp_path / "evidence-root"
    )

    assert tuple(inspect.signature(create_app).parameters) == ("settings",)
    production = create_app(ApiSettings(evidence_root=fixture_root))
    with TestClient(production, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{profile.evidence_id}")
    assert response.status_code == 503

    injected = _create_app_with_evidence_registry(
        ApiSettings(evidence_root=fixture_root),
        evidence_registry={profile.evidence_id: registration},
    )
    with TestClient(injected, base_url="http://127.0.0.1") as client:
        response = client.get(f"/evidence/{profile.evidence_id}")
    assert response.status_code == 200


def test_relative_and_overlapping_evidence_roots_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="absolute path"):
        ApiSettings(evidence_root=Path("relative-evidence"))
    with pytest.raises(ValueError, match="database path"):
        ApiSettings(
            database_path=tmp_path / "state.sqlite3",
            evidence_root=tmp_path,
        )
    with pytest.raises(ValueError, match="artifact root"):
        ApiSettings(artifact_root=tmp_path, evidence_root=tmp_path)
    with pytest.raises(ValueError, match="application state directory"):
        ApiSettings(
            application_state_dir=tmp_path,
            evidence_root=tmp_path,
        )


def test_missing_configured_root_returns_controlled_unavailable(tmp_path):
    missing_root = tmp_path / "missing-evidence-root"
    with _client(missing_root) as client:
        response = client.get(f"/evidence/{EVIDENCE_ID}")

    _unavailable(response)
    assert str(missing_root) not in response.text
