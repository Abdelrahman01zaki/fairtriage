"""Focused tests for the FairTriage SQLite experiment lifecycle repository."""

import json
import sqlite3
import subprocess
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

import pytest

from ai_intelligence_lab.fairtriage.benchmark import experiment_manifest as b1
from ai_intelligence_lab.fairtriage.benchmark import grid as b1_grid
from ai_intelligence_lab.fairtriage.benchmark import runner as b1_runner
from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON
from fairtriage_api.errors import ApiError
from fairtriage_api.repository import (
    ExperimentRecord,
    ExperimentRepository,
    InvalidExperimentInputError,
    InvalidTransitionError,
    LifecycleStatus,
    RepositoryBusyError,
    TransitionConflictError,
    canonical_manifest_digest,
    canonical_manifest_text,
)
from fairtriage_api.settings import ApiSettings
from fairtriage_api.storage import connection_factory, initialize_database

VALID_ID = "11111111-1111-4111-8111-111111111111"
SECOND_ID = "22222222-2222-4222-8222-222222222222"


def _settings(tmp_path: Path) -> ApiSettings:
    return ApiSettings(
        database_path=tmp_path / "fairtriage.sqlite3",
        artifact_root=tmp_path / "artifacts",
        sqlite_busy_timeout_ms=500,
    )


def _repository(tmp_path: Path) -> ExperimentRepository:
    settings = _settings(tmp_path)
    settings.artifact_root.mkdir(parents=True, exist_ok=True)
    initialize_database(settings)
    return ExperimentRepository(settings)


def _register(
    repository: ExperimentRepository,
    experiment_id: str = VALID_ID,
) -> ExperimentRecord:
    """Use a deterministic generated UUID without exposing it through the API."""
    with patch(
        "fairtriage_api.repository.uuid.uuid4",
        return_value=UUID(experiment_id),
    ):
        return repository.register_ui_experiment(_ui_request())


def _seed_existing_status(
    repository: ExperimentRepository,
    experiment_id: str,
    status: LifecycleStatus,
) -> None:
    """Represent a pre-existing lifecycle row without enabling that transition."""
    with connection_factory(repository.settings) as connection:
        connection.execute(
            "UPDATE experiments SET status = ? WHERE experiment_id = ?",
            (status.value, experiment_id),
        )


def _manifest(workflow: str = "base_grid") -> dict[str, object]:
    return {
        "schema": "fairtriage.experiment",
        "schema_version": 1,
        "workflow": workflow,
        "selected_specs": [{"name": "cell", "spec_hash": "0" * 64}],
        "seeds": [1],
        "policies": ["greedy"],
        "generation": {"mode": "probabilistic", "global": None, "per_spec": None},
        "simulation": {"horizon": 1500.0, "stay_minutes": None},
        "output": "server-owned-output",
    }


def _ui_request(workflow: str = "base_grid") -> dict[str, object]:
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
        "simulation": {"horizon": DEFAULT_HORIZON, "stay_minutes": None},
    }


def test_register_ui_request_creates_only_queued_metadata_and_empty_allocation(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    artifact_root = repository.settings.artifact_root

    record = repository.register_ui_experiment(_ui_request())

    manifest = json.loads(record.manifest_json)
    canonical = canonical_manifest_text(manifest)
    output = Path(manifest["output"])
    experiment_directory = output.parent
    assert record.status == LifecycleStatus.QUEUED
    assert record.run_index == 0
    assert record.run_count == 1
    assert UUID(record.experiment_id).version == 4
    assert output.is_absolute()
    assert output == artifact_root / "experiments" / record.experiment_id / "bundle"
    assert experiment_directory.is_dir()
    assert list(experiment_directory.iterdir()) == []
    assert not output.exists()
    assert record.manifest_json == canonical
    assert record.manifest_sha256 == canonical_manifest_digest(canonical)
    assert repository.get_experiment(record.experiment_id) == record


def test_register_ui_request_rejects_invalid_input_without_allocating_artifacts(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    invalid_request = _ui_request()
    invalid_request["workflow"] = "unknown"

    with pytest.raises(ApiError):
        repository.register_ui_experiment(invalid_request)

    assert not (repository.settings.artifact_root / "experiments").exists()
    assert repository.list_experiments() == ()


def test_no_public_insert_method_accepts_arbitrary_manifest_or_output_path(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    caller_selected_output = _ui_request()
    caller_selected_output["output"] = str(tmp_path / "outside" / "bundle")

    assert not hasattr(repository, "create_experiment")
    for request in (_manifest(), caller_selected_output):
        with pytest.raises(ApiError):
            repository.register_ui_experiment(request)

    assert not (repository.settings.artifact_root / "experiments").exists()
    assert repository.list_experiments() == ()


def test_each_successful_registration_gets_a_distinct_server_allocation(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)

    first = repository.register_ui_experiment(_ui_request())
    second = repository.register_ui_experiment(_ui_request())

    first_output = Path(json.loads(first.manifest_json)["output"])
    second_output = Path(json.loads(second.manifest_json)["output"])
    assert first.experiment_id != second.experiment_id
    assert first.status == LifecycleStatus.QUEUED
    assert second.status == LifecycleStatus.QUEUED
    assert first_output != second_output
    assert first_output.parent.is_dir()
    assert second_output.parent.is_dir()


def test_registration_does_not_invoke_simulation_or_subprocess(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_if_executed(*_args: object, **_kwargs: object) -> None:
        pytest.fail("registration must not dispatch scientific work")

    monkeypatch.setattr(subprocess, "Popen", fail_if_executed)
    monkeypatch.setattr(subprocess, "run", fail_if_executed)
    monkeypatch.setattr(b1_runner, "run_experiment", fail_if_executed)
    monkeypatch.setattr(b1_grid, "run_grid", fail_if_executed)

    repository = _repository(tmp_path)
    record = repository.register_ui_experiment(_ui_request())

    assert record.status == LifecycleStatus.QUEUED


def test_get_existing_and_missing_experiment(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    record = _register(repository)

    assert repository.get_experiment(record.experiment_id) == record
    assert repository.get_experiment(SECOND_ID) is None


def test_get_missing_id_requires_canonical_uuid(tmp_path: Path) -> None:
    repository = _repository(tmp_path)

    with pytest.raises(InvalidExperimentInputError):
        repository.get_experiment("missing")


def test_list_empty_and_deterministic_order(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    assert repository.list_experiments() == ()

    first = _register(repository, VALID_ID)
    second = _register(repository, SECOND_ID)

    rows = repository.list_experiments(limit=10)
    assert tuple(row.experiment_id for row in rows) == (
        first.experiment_id,
        second.experiment_id,
    )


def test_list_status_filter_and_pagination(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository, VALID_ID)
    _register(repository, SECOND_ID)

    assert len(repository.list_experiments(limit=1, offset=0)) == 1
    assert len(repository.list_experiments(limit=1, offset=1)) == 1
    assert repository.list_experiments(limit=1, offset=2) == ()
    assert len(repository.list_experiments(status="queued")) == 2


def test_list_rejects_invalid_status_and_pagination(tmp_path: Path) -> None:
    repository = _repository(tmp_path)

    with pytest.raises(InvalidExperimentInputError):
        repository.list_experiments(status="unknown")
    with pytest.raises(InvalidExperimentInputError):
        repository.list_experiments(limit=0)
    with pytest.raises(InvalidExperimentInputError):
        repository.list_experiments(limit=201)
    with pytest.raises(InvalidExperimentInputError):
        repository.list_experiments(offset=-1)


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (LifecycleStatus.QUEUED, LifecycleStatus.CANCELLED),
        (LifecycleStatus.RUNNING, LifecycleStatus.CANCEL_REQUESTED),
    ],
)
def test_approved_valid_transitions(
    tmp_path: Path,
    from_status: LifecycleStatus,
    to_status: LifecycleStatus,
) -> None:
    repository = _repository(tmp_path)
    _register(repository)
    if from_status == LifecycleStatus.RUNNING:
        _seed_existing_status(repository, VALID_ID, from_status)

    record = repository.transition_experiment(VALID_ID, from_status, to_status)
    assert record.status == to_status


def test_queued_to_running_is_rejected_without_mutating_the_record(
    tmp_path: Path,
) -> None:
    repository = _repository(tmp_path)
    record = _register(repository)

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            record.experiment_id,
            LifecycleStatus.QUEUED,
            LifecycleStatus.RUNNING,
        )

    assert repository.get_experiment(record.experiment_id) == record


def test_running_to_completed_is_not_auto_allowed(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)
    _seed_existing_status(repository, VALID_ID, LifecycleStatus.RUNNING)

    # C1.2-C has no artifact verification primitive, so completed remains unavailable.
    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            VALID_ID,
            LifecycleStatus.RUNNING,
            LifecycleStatus.COMPLETED,
        )


@pytest.mark.parametrize(
    ("from_status", "to_status"),
    [
        (LifecycleStatus.QUEUED, LifecycleStatus.RUNNING),
        (LifecycleStatus.QUEUED, LifecycleStatus.COMPLETED),
        (LifecycleStatus.QUEUED, LifecycleStatus.FAILED),
        (LifecycleStatus.QUEUED, LifecycleStatus.TIMED_OUT),
        (LifecycleStatus.QUEUED, LifecycleStatus.INTERRUPTED),
        (LifecycleStatus.RUNNING, LifecycleStatus.QUEUED),
        (LifecycleStatus.RUNNING, LifecycleStatus.CANCELLED),
        (LifecycleStatus.RUNNING, LifecycleStatus.FAILED),
        (LifecycleStatus.RUNNING, LifecycleStatus.TIMED_OUT),
        (LifecycleStatus.RUNNING, LifecycleStatus.INTERRUPTED),
        (LifecycleStatus.CANCEL_REQUESTED, LifecycleStatus.CANCELLED),
        (LifecycleStatus.CANCEL_REQUESTED, LifecycleStatus.FAILED),
        (LifecycleStatus.CANCEL_REQUESTED, LifecycleStatus.TIMED_OUT),
        (LifecycleStatus.CANCEL_REQUESTED, LifecycleStatus.RUNNING),
        (LifecycleStatus.CANCEL_REQUESTED, LifecycleStatus.COMPLETED),
        (LifecycleStatus.COMPLETED, LifecycleStatus.RUNNING),
        (LifecycleStatus.FAILED, LifecycleStatus.RUNNING),
        (LifecycleStatus.CANCELLED, LifecycleStatus.RUNNING),
        (LifecycleStatus.TIMED_OUT, LifecycleStatus.RUNNING),
        (LifecycleStatus.INTERRUPTED, LifecycleStatus.RUNNING),
    ],
)
def test_prohibited_transitions(
    tmp_path: Path,
    from_status: LifecycleStatus,
    to_status: LifecycleStatus,
) -> None:
    repository = _repository(tmp_path)
    _register(repository)

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(VALID_ID, from_status, to_status)


def test_expected_state_conflict_is_not_partial(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            VALID_ID,
            LifecycleStatus.RUNNING,
            LifecycleStatus.CANCELLED,
        )

    record = repository.get_experiment(VALID_ID)
    assert record is not None
    assert record.status == LifecycleStatus.QUEUED


def test_terminal_states_are_immutable(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)
    repository.transition_experiment(
        VALID_ID, LifecycleStatus.QUEUED, LifecycleStatus.CANCELLED
    )

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            VALID_ID,
            LifecycleStatus.CANCELLED,
            LifecycleStatus.RUNNING,
        )


def test_cancel_request_timestamp_is_monotonic(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)
    _seed_existing_status(repository, VALID_ID, LifecycleStatus.RUNNING)

    requested = repository.transition_experiment(
        VALID_ID,
        LifecycleStatus.RUNNING,
        LifecycleStatus.CANCEL_REQUESTED,
    )

    assert requested.cancel_requested_at_ms is not None
    assert requested.updated_at_ms >= requested.created_at_ms


def test_queued_cancellation_updates_expected_timestamp(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)

    record = repository.transition_experiment(
        VALID_ID,
        LifecycleStatus.QUEUED,
        LifecycleStatus.CANCELLED,
    )
    assert record.finished_at_ms is not None
    assert record.updated_at_ms >= record.created_at_ms


def test_interrupted_is_terminal_without_rerun(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)
    _seed_existing_status(repository, VALID_ID, LifecycleStatus.INTERRUPTED)

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            VALID_ID,
            LifecycleStatus.INTERRUPTED,
            LifecycleStatus.RUNNING,
        )

    record = repository.get_experiment(VALID_ID)
    assert record is not None
    assert record.status == LifecycleStatus.INTERRUPTED


def test_two_competing_transitions_produce_one_winner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    settings.artifact_root.mkdir(parents=True)
    initialize_database(settings)
    first = ExperimentRepository(settings)
    second = ExperimentRepository(settings)
    _register(first)

    first_winner = first.transition_experiment(
        VALID_ID,
        LifecycleStatus.QUEUED,
        LifecycleStatus.CANCELLED,
    )
    assert first_winner.status == LifecycleStatus.CANCELLED

    with pytest.raises(TransitionConflictError):
        second.transition_experiment(
            VALID_ID,
            LifecycleStatus.QUEUED,
            LifecycleStatus.CANCELLED,
        )

    record = first.get_experiment(VALID_ID)
    assert record is not None
    assert record.status == LifecycleStatus.CANCELLED


def test_failed_transition_rolls_back_partial_changes(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    _register(repository)

    with pytest.raises(InvalidTransitionError):
        repository.transition_experiment(
            VALID_ID,
            LifecycleStatus.QUEUED,
            LifecycleStatus.COMPLETED,
        )

    record = repository.get_experiment(VALID_ID)
    assert record is not None
    assert record.status == LifecycleStatus.QUEUED
    assert record.updated_at_ms == record.created_at_ms


def test_other_integrity_error_is_not_classified_as_duplicate(tmp_path: Path) -> None:
    repository = _repository(tmp_path)
    settings = repository.settings
    with connection_factory(settings) as connection:
        connection.execute("BEGIN")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "33333333-3333-4333-8333-333333333333",
                    "invalid-status",
                    "base_grid",
                    "{}",
                    "0" * 64,
                    1,
                    1,
                    0,
                    1,
                ),
            )
        connection.execute("ROLLBACK")

    with pytest.raises(ApiError):
        repository.register_ui_experiment({"workflow": "base_grid", "bad": object()})


def test_busy_error_is_safe_and_removes_empty_registration_allocation(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    settings.artifact_root.mkdir(parents=True)
    initialize_database(settings)

    with connection_factory(settings) as blocker:
        blocker.execute("BEGIN IMMEDIATE")
        repository = ExperimentRepository(settings)
        with pytest.raises(RepositoryBusyError):
            repository.register_ui_experiment(_ui_request())

    assert list((settings.artifact_root / "experiments").iterdir()) == []
