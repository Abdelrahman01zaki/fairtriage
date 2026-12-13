"""Typed configuration for the local FairTriage API application."""

import ntpath
import os
from dataclasses import dataclass
from pathlib import Path

_DEFAULT_EVIDENCE_ROOT = Path(__file__).resolve().parents[3] / "defense-evidence"


@dataclass(frozen=True, slots=True)
class ApiSettings:
    """Immutable application metadata, injectable when constructing the app."""

    title: str = "FairTriage API"
    version: str = "0.0.0"
    database_path: Path | None = None
    artifact_root: Path | None = None
    sqlite_busy_timeout_ms: int = 5000
    # None preserves health-only startup; a configured directory enables ownership.
    application_state_dir: Path | None = None
    # Server-owned evidence root; clients select only an allowlisted evidence ID.
    evidence_root: Path | None = _DEFAULT_EVIDENCE_ROOT

    def __post_init__(self) -> None:
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValueError("API title must be a non-empty string")
        if not isinstance(self.version, str) or not self.version.strip():
            raise ValueError("API version must be a non-empty string")
        if not isinstance(self.sqlite_busy_timeout_ms, int):
            raise ValueError("SQLite busy timeout must be an integer")
        if isinstance(self.sqlite_busy_timeout_ms, bool):
            raise ValueError("SQLite busy timeout must be an integer")
        if not 1 <= self.sqlite_busy_timeout_ms <= 60000:
            raise ValueError("SQLite busy timeout must be between 1 and 60000 ms")

        if self.database_path is not None:
            object.__setattr__(
                self,
                "database_path",
                _server_owned_path(self.database_path, "database path"),
            )
        if self.artifact_root is not None:
            object.__setattr__(
                self,
                "artifact_root",
                _server_owned_path(self.artifact_root, "artifact root"),
            )

        if self.application_state_dir is not None:
            object.__setattr__(
                self,
                "application_state_dir",
                _application_state_directory(self.application_state_dir),
            )
            if self.artifact_root is not None and _paths_overlap(
                self.application_state_dir, self.artifact_root
            ):
                raise ValueError(
                    "application state directory and artifact root must be separate"
                )

        if self.database_path is not None and self.artifact_root is not None:
            database = self.database_path.resolve(strict=False)
            artifact = self.artifact_root.resolve(strict=False)
            if database == artifact:
                raise ValueError("database path and artifact root must be separate")

            try:
                database.relative_to(artifact)
            except ValueError:
                pass
            else:
                raise ValueError("database file must not be inside the artifact root")

            try:
                artifact.relative_to(database)
            except ValueError:
                pass
            else:
                raise ValueError("artifact root must not be inside the database path")

        if self.evidence_root is not None:
            evidence_value = Path(self.evidence_root)
            if not evidence_value.is_absolute():
                raise ValueError("evidence root must be an absolute path")
            evidence_root = _server_owned_path(evidence_value, "evidence root")
            object.__setattr__(self, "evidence_root", evidence_root)

            protected_paths = (
                (self.database_path, "database path"),
                (self.artifact_root, "artifact root"),
                (self.application_state_dir, "application state directory"),
            )
            for protected_path, protected_name in protected_paths:
                if protected_path is not None and _paths_overlap(
                    evidence_root, protected_path
                ):
                    raise ValueError(
                        f"evidence root and {protected_name} must be separate"
                    )


def _application_state_directory(value: Path | str) -> Path:
    """Require an existing absolute state directory; Windows identity is rechecked by the adapter."""
    if not isinstance(value, (Path, str)):
        raise ValueError("application state directory must be a path")
    path = Path(value)
    if "\x00" in os.fspath(value):
        raise ValueError("application state directory must not contain a NUL byte")
    is_reserved = getattr(os.path, "isreserved", None)
    if is_reserved is not None and is_reserved(os.fspath(value)):
        raise ValueError("application state directory must not be reserved")
    if not path.is_absolute():
        raise ValueError("application state directory must be absolute")

    if os.name == "nt":
        raw_path = os.fspath(value)
        drive, tail = ntpath.splitdrive(raw_path)
        if (
            raw_path.startswith(("\\\\", "//"))
            or len(drive) != 2
            or drive[1] != ":"
            or not tail.startswith(("\\", "/"))
        ):
            raise ValueError(
                "application state directory must be a local drive path, not UNC or device path"
            )

    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise ValueError("application state directory must already exist") from None
    if not resolved.is_dir() or resolved.parent == resolved:
        raise ValueError(
            "application state directory must be an existing non-root directory"
        )
    return path


def _paths_overlap(first: Path, second: Path) -> bool:
    first = first.resolve(strict=False)
    second = second.resolve(strict=False)
    if first == second:
        return True
    try:
        first.relative_to(second)
        return True
    except ValueError:
        pass
    try:
        second.relative_to(first)
        return True
    except ValueError:
        return False


def _server_owned_path(value: Path | str, name: str) -> Path:
    """Normalize a server-supplied path without allowing request-style ambiguity."""
    if not isinstance(value, (Path, str)):
        raise ValueError(f"{name} must be a path")
    path = Path(value)
    if not str(path).strip():
        raise ValueError(f"{name} must not be empty")
    is_reserved = getattr(os.path, "isreserved", None)
    if is_reserved is not None and is_reserved(str(path)):
        raise ValueError(f"{name} must not be reserved")
    if "\x00" in str(path):
        raise ValueError(f"{name} must not contain a NUL byte")
    return path.expanduser().resolve(strict=False)
