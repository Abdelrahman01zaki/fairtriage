"""SQLite experiment lifecycle repository and queued-request registrar.

This module does not read or write B1 artifact contents, dispatch work, or manage
processes. UI requests are validated through the B1 manifest bridge; registration
reserves only an empty server-owned experiment directory and lifecycle row.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from time import time
from typing import Mapping

from fairtriage_api.manifest_bridge import build_validated_manifest
from fairtriage_api.settings import ApiSettings
from fairtriage_api.storage import connection_factory

LIFECYCLE_STATES = (
    "queued",
    "running",
    "cancel_requested",
    "completed",
    "failed",
    "cancelled",
    "timed_out",
    "interrupted",
)


class RepositoryError(RuntimeError):
    """Safe repository-level failure; callers receive no SQL or filesystem details."""


class DuplicateExperimentError(RepositoryError):
    pass


class ExperimentNotFoundError(RepositoryError):
    pass


class InvalidExperimentInputError(RepositoryError):
    pass


class InvalidTransitionError(RepositoryError):
    pass


class TransitionConflictError(RepositoryError):
    pass


class RepositoryBusyError(RepositoryError):
    pass


class LifecycleStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    CANCEL_REQUESTED = "cancel_requested"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMED_OUT = "timed_out"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class ExperimentRecord:
    experiment_id: str
    status: LifecycleStatus
    workflow: str
    manifest_json: str
    manifest_sha256: str
    created_at_ms: int
    updated_at_ms: int
    started_at_ms: int | None
    finished_at_ms: int | None
    cancel_requested_at_ms: int | None
    timed_out_at_ms: int | None
    interrupted_at_ms: int | None
    run_index: int
    run_count: int
    safe_error_code: str | None
    safe_error_summary: str | None
    recovery_reason_code: str | None


_VALID_TRANSITIONS: dict[LifecycleStatus, frozenset[LifecycleStatus]] = {
    LifecycleStatus.QUEUED: frozenset((LifecycleStatus.CANCELLED,)),
    LifecycleStatus.RUNNING: frozenset((LifecycleStatus.CANCEL_REQUESTED,)),
    LifecycleStatus.CANCEL_REQUESTED: frozenset(),
    LifecycleStatus.COMPLETED: frozenset(),
    LifecycleStatus.FAILED: frozenset(),
    LifecycleStatus.CANCELLED: frozenset(),
    LifecycleStatus.TIMED_OUT: frozenset(),
    LifecycleStatus.INTERRUPTED: frozenset(),
}


def utc_now_ms() -> int:
    """Return UTC epoch milliseconds; caller timestamps are never accepted."""
    return int(time() * 1000)


def canonical_manifest_text(manifest: Mapping[str, object]) -> str:
    """Serialize a complete already-validated manifest using B1 canonical bytes."""
    return json.dumps(
        manifest,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def canonical_manifest_digest(manifest_text: str) -> str:
    return hashlib.sha256(manifest_text.encode("utf-8")).hexdigest()


def _row_to_record(row: sqlite3.Row) -> ExperimentRecord:
    return ExperimentRecord(
        experiment_id=str(row["experiment_id"]),
        status=LifecycleStatus(str(row["status"])),
        workflow=str(row["workflow"]),
        manifest_json=str(row["manifest_json"]),
        manifest_sha256=str(row["manifest_sha256"]),
        created_at_ms=int(row["created_at_ms"]),
        updated_at_ms=int(row["updated_at_ms"]),
        started_at_ms=_optional_int(row["started_at_ms"]),
        finished_at_ms=_optional_int(row["finished_at_ms"]),
        cancel_requested_at_ms=_optional_int(row["cancel_requested_at_ms"]),
        timed_out_at_ms=_optional_int(row["timed_out_at_ms"]),
        interrupted_at_ms=_optional_int(row["interrupted_at_ms"]),
        run_index=int(row["run_index"]),
        run_count=int(row["run_count"]),
        safe_error_code=_optional_text(row["safe_error_code"]),
        safe_error_summary=_optional_text(row["safe_error_summary"]),
        recovery_reason_code=_optional_text(row["recovery_reason_code"]),
    )


def _optional_int(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise RepositoryError("invalid lifecycle timestamp")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            raise RepositoryError("invalid lifecycle timestamp") from None
    raise RepositoryError("invalid lifecycle timestamp")


def _optional_text(value: object) -> str | None:
    return None if value is None else str(value)


def _is_link_or_junction(path: Path) -> bool:
    if path.is_symlink():
        return True
    is_junction = getattr(path, "is_junction", None)
    return bool(is_junction is not None and is_junction())


def _require_confined_path(root: Path, path: Path) -> None:
    try:
        resolved = path.resolve(strict=False)
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        raise InvalidExperimentInputError(
            "artifact destination is outside the configured artifact root"
        ) from None


def _require_safe_child_directory(root: Path, path: Path) -> None:
    try:
        if _is_link_or_junction(path):
            raise InvalidExperimentInputError(
                "artifact destination must not be a symlink or reparse point"
            )
        if path.exists() and not path.is_dir():
            raise InvalidExperimentInputError(
                "artifact destination component is not a directory"
            )
        _require_confined_path(root, path)
    except (OSError, RuntimeError, ValueError):
        raise InvalidExperimentInputError(
            "artifact destination could not be validated"
        ) from None


def _remove_empty_allocation(path: Path) -> None:
    try:
        if _is_link_or_junction(path):
            raise RepositoryError("allocated path became a symlink or reparse point")
        path.rmdir()
    except FileNotFoundError:
        return
    except OSError:
        raise RepositoryError(
            "registration failed and the empty artifact allocation could not be removed"
        ) from None


class ExperimentRepository:
    """Lifecycle metadata with one validated queued-registration entry point.

    ``register_ui_experiment`` is the only supported application-level insertion
    path. This repository does not run scientific work or write B1 artifact
    contents; registration reserves an empty directory for a later bundle writer.
    """

    def __init__(self, settings: ApiSettings) -> None:
        self.settings = settings

    def register_ui_experiment(
        self,
        document: Mapping[str, object],
    ) -> ExperimentRecord:
        """Validate and register the sole supported queued-experiment input.

        The method performs no scientific work or worker dispatch. The manifest
        points to a unique, server-generated bundle destination under
        ``artifact_root``. An empty per-experiment directory is created immediately
        before metadata registration; no bundle files or simulation work are
        produced by this method.
        """
        artifact_root = self.settings.artifact_root
        if artifact_root is None:
            raise InvalidExperimentInputError("artifact root is not configured")
        try:
            root = artifact_root.resolve(strict=True)
        except (OSError, RuntimeError):
            raise InvalidExperimentInputError("artifact root is unavailable") from None
        if not root.is_dir():
            raise InvalidExperimentInputError("artifact root must be a directory")

        experiments_root = root / "experiments"
        _require_safe_child_directory(root, experiments_root)

        for _attempt in range(8):
            experiment_id = str(uuid.uuid4())
            experiment_directory = experiments_root / experiment_id
            if (
                _is_link_or_junction(experiment_directory)
                or experiment_directory.exists()
            ):
                continue
            bundle_path = experiment_directory / "bundle"
            _require_confined_path(root, bundle_path)

            validated = build_validated_manifest(
                document,
                server_output_allocation=bundle_path,
            )
            manifest = validated.to_dict()
            manifest_json = canonical_manifest_text(manifest)
            expected_digest = canonical_manifest_digest(manifest_json)

            allocation_created = False
            try:
                if not experiments_root.exists():
                    try:
                        experiments_root.mkdir()
                    except FileExistsError:
                        pass
                _require_safe_child_directory(root, experiments_root)
                experiment_directory.mkdir()
                allocation_created = True
                _require_safe_child_directory(root, experiment_directory)
            except FileExistsError:
                if allocation_created:
                    _remove_empty_allocation(experiment_directory)
                continue
            except (OSError, RuntimeError, ValueError):
                if allocation_created:
                    _remove_empty_allocation(experiment_directory)
                raise InvalidExperimentInputError(
                    "artifact destination could not be allocated safely"
                ) from None

            registration_error: Exception | None = None
            try:
                workflow = manifest.get("workflow")
                if workflow not in (
                    "base_grid",
                    "specialty_grid",
                    "repositioning_grid",
                ):
                    raise InvalidExperimentInputError("Unsupported workflow")
                if not _is_canonical_uuid_v4(experiment_id):
                    raise RepositoryError("generated experiment identifier is invalid")

                digest = canonical_manifest_digest(manifest_json)
                timestamp = utc_now_ms()
                with connection_factory(self.settings) as connection:
                    connection.row_factory = sqlite3.Row
                    connection.execute("BEGIN IMMEDIATE")
                    duplicate = connection.execute(
                        "SELECT 1 FROM experiments WHERE experiment_id = ?",
                        (experiment_id,),
                    ).fetchone()
                    if duplicate is not None:
                        connection.execute("ROLLBACK")
                        raise DuplicateExperimentError("experiment already exists")
                    connection.execute(
                        """
                        INSERT INTO experiments (
                            experiment_id, status, workflow, manifest_json, manifest_sha256,
                            created_at_ms, updated_at_ms, started_at_ms, finished_at_ms,
                            cancel_requested_at_ms, timed_out_at_ms, interrupted_at_ms,
                            run_index, run_count, safe_error_code, safe_error_summary,
                            recovery_reason_code
                        ) VALUES (?, 'queued', ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, NULL,
                                  0, 1, NULL, NULL, NULL)
                        """,
                        (
                            experiment_id,
                            workflow,
                            manifest_json,
                            digest,
                            timestamp,
                            timestamp,
                        ),
                    )
                    connection.execute("COMMIT")

                record = self.get_experiment(experiment_id)
                if record is None:
                    raise RepositoryError("created experiment could not be read")
                return record
            except DuplicateExperimentError:
                _remove_empty_allocation(experiment_directory)
                continue
            except sqlite3.IntegrityError:
                registration_error = InvalidExperimentInputError(
                    "manifest metadata violates lifecycle constraints"
                )
            except sqlite3.OperationalError as caught_error:
                if (
                    "locked" in str(caught_error).lower()
                    or "busy" in str(caught_error).lower()
                ):
                    registration_error = RepositoryBusyError(
                        "repository is temporarily busy"
                    )
                else:
                    registration_error = RepositoryError("repository operation failed")
            except Exception as caught_error:
                registration_error = caught_error

            if registration_error is None:
                raise RepositoryError("registration did not produce an outcome")
            try:
                persisted = self.get_experiment(experiment_id)
            except Exception:
                raise RepositoryError(
                    "registration outcome is uncertain; allocated path was retained"
                ) from None
            if persisted is not None:
                if persisted.manifest_sha256 == expected_digest:
                    return persisted
                raise RepositoryError(
                    "registration identifier conflicts with existing metadata"
                ) from None
            _remove_empty_allocation(experiment_directory)
            raise registration_error

        raise RepositoryBusyError("could not allocate a unique experiment destination")

    def get_experiment(self, experiment_id: str) -> ExperimentRecord | None:
        if not _is_canonical_uuid_v4(experiment_id):
            raise InvalidExperimentInputError(
                "experiment_id must be a canonical UUID v4"
            )
        try:
            with connection_factory(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                row = connection.execute(
                    """
                    SELECT experiment_id, status, workflow, manifest_json, manifest_sha256,
                           created_at_ms, updated_at_ms, started_at_ms, finished_at_ms,
                           cancel_requested_at_ms, timed_out_at_ms, interrupted_at_ms,
                           run_index, run_count, safe_error_code, safe_error_summary,
                           recovery_reason_code
                    FROM experiments
                    WHERE experiment_id = ?
                    """,
                    (experiment_id,),
                ).fetchone()
        except sqlite3.OperationalError as error:
            if "locked" in str(error).lower() or "busy" in str(error).lower():
                raise RepositoryBusyError("repository is temporarily busy") from None
            raise RepositoryError("repository operation failed") from None
        return None if row is None else _row_to_record(row)

    def list_experiments(
        self,
        *,
        limit: int = 50,
        offset: int = 0,
        status: LifecycleStatus | str | None = None,
    ) -> tuple[ExperimentRecord, ...]:
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 200
        ):
            raise InvalidExperimentInputError(
                "limit must be an integer from 1 through 200"
            )
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise InvalidExperimentInputError("offset must be a non-negative integer")

        if status is not None:
            try:
                status_value = LifecycleStatus(status).value
            except (TypeError, ValueError):
                raise InvalidExperimentInputError(
                    "unsupported lifecycle status"
                ) from None
        else:
            status_value = None

        parameters: list[object]
        if status_value is None:
            sql = """
                SELECT experiment_id, status, workflow, manifest_json, manifest_sha256,
                       created_at_ms, updated_at_ms, started_at_ms, finished_at_ms,
                       cancel_requested_at_ms, timed_out_at_ms, interrupted_at_ms,
                       run_index, run_count, safe_error_code, safe_error_summary,
                       recovery_reason_code
                FROM experiments
                ORDER BY created_at_ms ASC, experiment_id ASC
                LIMIT ? OFFSET ?
            """
            parameters = [limit, offset]
        else:
            sql = """
                SELECT experiment_id, status, workflow, manifest_json, manifest_sha256,
                       created_at_ms, updated_at_ms, started_at_ms, finished_at_ms,
                       cancel_requested_at_ms, timed_out_at_ms, interrupted_at_ms,
                       run_index, run_count, safe_error_code, safe_error_summary,
                       recovery_reason_code
                FROM experiments
                WHERE status = ?
                ORDER BY created_at_ms ASC, experiment_id ASC
                LIMIT ? OFFSET ?
            """
            parameters = [status_value, limit, offset]

        try:
            with connection_factory(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                rows = connection.execute(sql, tuple(parameters)).fetchall()
        except sqlite3.OperationalError as error:
            if "locked" in str(error).lower() or "busy" in str(error).lower():
                raise RepositoryBusyError("repository is temporarily busy") from None
            raise RepositoryError("repository operation failed") from None
        return tuple(_row_to_record(row) for row in rows)

    def transition_experiment(
        self,
        experiment_id: str,
        from_status: LifecycleStatus | str,
        to_status: LifecycleStatus | str,
    ) -> ExperimentRecord:
        if not _is_canonical_uuid_v4(experiment_id):
            raise InvalidExperimentInputError(
                "experiment_id must be a canonical UUID v4"
            )
        try:
            current = LifecycleStatus(from_status)
            target = LifecycleStatus(to_status)
        except (TypeError, ValueError):
            raise InvalidTransitionError("unsupported lifecycle state") from None

        if target == LifecycleStatus.RUNNING:
            raise InvalidTransitionError("running requires execution evidence")
        if target not in _VALID_TRANSITIONS.get(current, frozenset()):
            raise InvalidTransitionError("transition is not permitted")

        timestamp = utc_now_ms()
        set_parts: list[str] = ["status = ?", "updated_at_ms = ?"]
        parameters: list[object] = [target.value, timestamp]

        if target == LifecycleStatus.CANCELLED:
            set_parts.append("finished_at_ms = ?")
            parameters.append(timestamp)
        if target == LifecycleStatus.CANCEL_REQUESTED:
            set_parts.append("cancel_requested_at_ms = ?")
            parameters.append(timestamp)

        parameters.extend((experiment_id, current.value))
        sql = (
            "UPDATE experiments SET "
            + ", ".join(set_parts)
            + " WHERE experiment_id = ? AND status = ?"
        )

        try:
            with connection_factory(self.settings) as connection:
                connection.row_factory = sqlite3.Row
                connection.execute("BEGIN IMMEDIATE")
                existing = connection.execute(
                    """
                    SELECT created_at_ms, updated_at_ms, cancel_requested_at_ms
                    FROM experiments
                    WHERE experiment_id = ?
                    """,
                    (experiment_id,),
                ).fetchone()
                if existing is None:
                    connection.execute("ROLLBACK")
                    raise TransitionConflictError("expected current state conflict")

                lifecycle_values = tuple(existing)
                if timestamp < int(lifecycle_values[1]):
                    connection.execute("ROLLBACK")
                    raise InvalidTransitionError("transition timestamp moves backwards")

                if target == LifecycleStatus.CANCEL_REQUESTED:
                    if lifecycle_values[2] is not None:
                        connection.execute("ROLLBACK")
                        raise InvalidTransitionError(
                            "cancellation was already requested"
                        )

                cursor = connection.execute(sql, tuple(parameters))
                if cursor.rowcount != 1:
                    connection.execute("ROLLBACK")
                    raise TransitionConflictError("expected current state conflict")
                connection.execute("COMMIT")
        except TransitionConflictError:
            raise
        except sqlite3.IntegrityError:
            raise InvalidTransitionError(
                "transition violates lifecycle constraints"
            ) from None
        except sqlite3.OperationalError as error:
            if "locked" in str(error).lower() or "busy" in str(error).lower():
                raise RepositoryBusyError("repository is temporarily busy") from None
            raise RepositoryError("repository operation failed") from None

        record = self.get_experiment(experiment_id)
        if record is None:
            raise RepositoryError("updated experiment could not be read")
        return record


def _is_canonical_uuid_v4(value: object) -> bool:
    if not isinstance(value, str):
        return False
    try:
        parsed = uuid.UUID(value)
    except (ValueError, AttributeError, TypeError):
        return False
    return parsed.version == 4 and str(parsed) == value and value == value.lower()
