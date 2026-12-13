"""SQLite storage foundation for FairTriage lifecycle metadata."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from fairtriage_api.settings import ApiSettings

SCHEMA_VERSION = 2
_UUID4_GLOB = (
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-"
    "[89ab][0-9a-f][0-9a-f][0-9a-f]-"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]"
    "[0-9a-f][0-9a-f][0-9a-f][0-9a-f]"
)


class StorageConfigurationError(ValueError):
    """Raised when server-owned storage configuration is unsafe or incomplete."""


class MigrationError(RuntimeError):
    """Raised when a database is incompatible or migration fails."""


def _resolve_database_path(settings: ApiSettings) -> Path:
    if settings.database_path is None:
        raise StorageConfigurationError("database path is not configured")
    database_path = settings.database_path.resolve(strict=False)
    if database_path.name in {"", ".", ".."}:
        raise StorageConfigurationError("database path must name a database file")
    if database_path.suffix.lower() not in {"", ".sqlite", ".sqlite3", ".db"}:
        raise StorageConfigurationError("database path must use a SQLite file suffix")
    if database_path.exists() and not database_path.is_file():
        raise StorageConfigurationError("database path must refer to a regular file")

    if settings.artifact_root is not None:
        artifact_root = settings.artifact_root.resolve(strict=False)
        if database_path == artifact_root:
            raise StorageConfigurationError(
                "database path and artifact root must be separate"
            )
        try:
            database_path.relative_to(artifact_root)
        except ValueError:
            pass
        else:
            raise StorageConfigurationError(
                "database file must not be inside the artifact root"
            )
        try:
            artifact_root.relative_to(database_path)
        except ValueError:
            pass
        else:
            raise StorageConfigurationError(
                "artifact root must not be inside the database path"
            )

    return database_path


@contextmanager
def connection_factory(settings: ApiSettings) -> Iterator[sqlite3.Connection]:
    """Open a short-lived connection with enforced foreign keys and busy timeout."""
    database_path = _resolve_database_path(settings)
    database_path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(
        str(database_path),
        timeout=settings.sqlite_busy_timeout_ms / 1000,
        isolation_level=None,
    )
    try:
        connection.execute(f"PRAGMA busy_timeout = {settings.sqlite_busy_timeout_ms}")
        connection.execute("PRAGMA foreign_keys = ON")
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()
        if foreign_keys is None or foreign_keys[0] != 1:
            raise StorageConfigurationError(
                "SQLite foreign-key enforcement is unavailable"
            )
        yield connection
    finally:
        connection.close()


def discover_migrations(
    package_directory: Path | None = None,
) -> tuple[tuple[int, str, str], ...]:
    """Load ordered versioned SQL migration files without implicit commits."""
    directory = package_directory or Path(__file__).with_name("migrations")
    migrations: list[tuple[int, str, str]] = []
    seen: set[int] = set()

    if not directory.is_dir():
        raise MigrationError("migration directory does not exist")

    for path in sorted(directory.glob("*.sql")):
        stem = path.stem
        prefix, separator, remainder = stem.partition("_")
        if not separator:
            raise MigrationError(f"invalid migration filename: {path.name}")
        if not prefix.isdigit() or not remainder:
            raise MigrationError(f"invalid migration filename: {path.name}")
        version = int(prefix)
        if version == 0:
            raise MigrationError("migration version must start at 1")
        if version in seen:
            raise MigrationError(f"duplicate migration version: {version}")
        seen.add(version)
        migrations.append((version, path.name, path.read_text(encoding="utf-8")))

    if not migrations:
        raise MigrationError("no migrations are available")

    if migrations[0][0] != 1:
        raise MigrationError("migration versions must start at 1")
    for previous, current in zip(migrations, migrations[1:], strict=False):
        if current[0] != previous[0] + 1:
            raise MigrationError(
                f"migration versions must be contiguous; found {previous[0]} and {current[0]}"
            )

    return tuple(migrations)


def initialize_database(
    settings: ApiSettings,
    *,
    migrations_directory: Path | None = None,
) -> int:
    """Initialize or validate a database with transactional ordered migrations."""
    migrations = discover_migrations(migrations_directory)
    latest_version = migrations[-1][0]

    if latest_version > SCHEMA_VERSION:
        raise MigrationError(
            f"application schema version {SCHEMA_VERSION} is older than migration version {latest_version}"
        )

    with connection_factory(settings) as connection:
        try:
            connection.execute("BEGIN IMMEDIATE")

            current = connection.execute("PRAGMA user_version").fetchone()
            if current is None:
                raise MigrationError("unable to read SQLite PRAGMA user_version")
            current_version = int(current[0])

            if current_version > latest_version:
                raise MigrationError(
                    f"database schema version {current_version} is newer than application schema version {latest_version}"
                )
            if current_version > SCHEMA_VERSION:
                raise MigrationError(
                    f"database schema version {current_version} is newer than application schema version {SCHEMA_VERSION}"
                )

            _validate_database_schema(connection, current_version)

            for version, filename, sql in migrations:
                if version <= current_version:
                    continue
                if version != current_version + 1:
                    raise MigrationError(
                        f"missing migration version {current_version + 1} before {filename}"
                    )

                for statement in _split_sql_statements(sql):
                    connection.execute(statement)
                connection.execute(f"PRAGMA user_version = {version}")
                current_version = version

            _validate_database_schema(connection, current_version)
            connection.execute("COMMIT")
        except sqlite3.Error:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise MigrationError("migration failed") from None
        except MigrationError:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        except Exception:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise

        final_row = connection.execute("PRAGMA user_version").fetchone()
        if final_row is None:
            raise MigrationError("unable to verify SQLite PRAGMA user_version")
        final_version = int(final_row[0])
        if final_version != latest_version:
            raise MigrationError(
                f"database user_version is {final_version}; expected {latest_version}"
            )
        if final_version != SCHEMA_VERSION:
            raise MigrationError(
                f"database user_version is {final_version}; application expects {SCHEMA_VERSION}"
            )
        return final_version


def _normalize_schema_sql(sql: str) -> str:
    """Normalize only whitespace and quote style for selected schema invariants."""
    return " ".join(sql.replace("`", '"').lower().split())


def _table_columns(
    connection: sqlite3.Connection, table_name: str
) -> dict[str, tuple[str, int]]:
    rows = connection.execute(f'PRAGMA table_info("{table_name}")').fetchall()
    return {str(row[1]): (str(row[2]).upper(), int(row[3])) for row in rows}


def _validate_database_schema(
    connection: sqlite3.Connection, user_version: int
) -> None:
    """Reject unexpected fresh objects and incompatible version-1 schemas."""
    user_tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    user_objects = {
        (row[0], row[1])
        for row in connection.execute(
            "SELECT type, name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'"
        )
    }

    if user_version == 0:
        if user_tables or user_objects:
            raise MigrationError(
                "database has unexpected schema objects at user_version 0"
            )
        return

    if user_version == 1:
        required_tables = {"experiments", "artifact_bundles", "execution_attempts"}
        if not required_tables.issubset(user_tables):
            missing = sorted(required_tables - user_tables)
            raise MigrationError(
                f"database user_version 1 is missing required tables: {', '.join(missing)}"
            )

        unexpected_tables = sorted(user_tables - required_tables)
        if unexpected_tables:
            raise MigrationError(
                "database user_version 1 has noncanonical schema objects: "
                f"tables {', '.join(unexpected_tables)}"
            )

        canonical_indexes = {
            "experiments": {
                "idx_experiments_status_created",
                "idx_experiments_status_updated",
            },
            "artifact_bundles": {"idx_artifact_bundles_state"},
            "execution_attempts": {
                "idx_execution_attempts_experiment_state",
                "idx_execution_attempts_owner",
            },
        }
        unexpected_objects = []
        for object_type, object_name, table_name in connection.execute(
            "SELECT type, name, tbl_name FROM sqlite_schema "
            "WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall():
            if object_type == "table" and object_name in required_tables:
                continue
            if object_type == "index" and object_name in canonical_indexes.get(
                str(table_name), set()
            ):
                continue
            unexpected_objects.append(f"{object_type} {object_name} on {table_name}")
        if unexpected_objects:
            raise MigrationError(
                "database user_version 1 has noncanonical schema objects: "
                f"{', '.join(sorted(unexpected_objects))}"
            )

        experiment_columns = {
            "experiment_id": ("TEXT", 1),
            "status": ("TEXT", 1),
            "workflow": ("TEXT", 1),
            "manifest_json": ("TEXT", 1),
            "manifest_sha256": ("TEXT", 1),
            "created_at_ms": ("INTEGER", 1),
            "updated_at_ms": ("INTEGER", 1),
            "started_at_ms": ("INTEGER", 0),
            "finished_at_ms": ("INTEGER", 0),
            "cancel_requested_at_ms": ("INTEGER", 0),
            "timed_out_at_ms": ("INTEGER", 0),
            "interrupted_at_ms": ("INTEGER", 0),
            "run_index": ("INTEGER", 1),
            "run_count": ("INTEGER", 1),
            "safe_error_code": ("TEXT", 0),
            "safe_error_summary": ("TEXT", 0),
            "recovery_reason_code": ("TEXT", 0),
        }
        artifact_columns = {
            "artifact_id": ("TEXT", 1),
            "experiment_id": ("TEXT", 1),
            "relative_path": ("TEXT", 1),
            "bundle_state": ("TEXT", 1),
            "bundle_manifest_sha256": ("TEXT", 0),
            "created_at_ms": ("INTEGER", 1),
            "published_at_ms": ("INTEGER", 0),
        }
        attempt_columns = {
            "attempt_id": ("TEXT", 1),
            "experiment_id": ("TEXT", 1),
            "attempt_number": ("INTEGER", 1),
            "owner_instance_id": ("TEXT", 1),
            "process_id": ("INTEGER", 0),
            "process_started_at_ms": ("INTEGER", 0),
            "attempt_state": ("TEXT", 1),
            "claimed_at_ms": ("INTEGER", 0),
            "heartbeat_at_ms": ("INTEGER", 0),
            "ended_at_ms": ("INTEGER", 0),
        }

        required_schemas = {
            "experiments": experiment_columns,
            "artifact_bundles": artifact_columns,
            "execution_attempts": attempt_columns,
        }
        primary_key_columns = {
            "experiments": "experiment_id",
            "artifact_bundles": "artifact_id",
            "execution_attempts": "attempt_id",
        }
        for table_name, required_columns in required_schemas.items():
            actual = _table_columns(connection, table_name)
            for column_name, (declared_type, not_null) in required_columns.items():
                if column_name not in actual:
                    raise MigrationError(
                        f"database user_version 1 table {table_name} is missing column {column_name}"
                    )
                actual_type, actual_not_null = actual[column_name]
                if actual_type != declared_type:
                    raise MigrationError(
                        f"database user_version 1 table {table_name} column {column_name} has type {actual_type}, expected {declared_type}"
                    )
                primary_key = primary_key_columns.get(table_name)
                is_primary_key = primary_key == column_name
                if not is_primary_key and actual_not_null != not_null:
                    raise MigrationError(
                        f"database user_version 1 table {table_name} column {column_name} has incompatible NOT NULL property"
                    )

        canonical_rebuild_columns = {
            "artifact_bundles": (
                ("artifact_id", "TEXT", 0, None, 1, 0),
                ("experiment_id", "TEXT", 1, None, 0, 0),
                ("relative_path", "TEXT", 1, None, 0, 0),
                ("bundle_state", "TEXT", 1, None, 0, 0),
                ("bundle_manifest_sha256", "TEXT", 0, None, 0, 0),
                ("created_at_ms", "INTEGER", 1, None, 0, 0),
                ("published_at_ms", "INTEGER", 0, None, 0, 0),
            ),
            "execution_attempts": (
                ("attempt_id", "TEXT", 0, None, 1, 0),
                ("experiment_id", "TEXT", 1, None, 0, 0),
                ("attempt_number", "INTEGER", 1, None, 0, 0),
                ("owner_instance_id", "TEXT", 1, None, 0, 0),
                ("process_id", "INTEGER", 0, None, 0, 0),
                ("process_started_at_ms", "INTEGER", 0, None, 0, 0),
                ("attempt_state", "TEXT", 1, None, 0, 0),
                ("claimed_at_ms", "INTEGER", 0, None, 0, 0),
                ("heartbeat_at_ms", "INTEGER", 0, None, 0, 0),
                ("ended_at_ms", "INTEGER", 0, None, 0, 0),
            ),
        }
        for table_name, expected_layout in canonical_rebuild_columns.items():
            rows = connection.execute(f'PRAGMA table_xinfo("{table_name}")').fetchall()
            actual_layout = tuple(
                (
                    str(row[1]),
                    str(row[2]).upper(),
                    int(row[3]),
                    row[4],
                    int(row[5]),
                    int(row[6]),
                )
                for row in rows
            )
            if actual_layout != expected_layout:
                raise MigrationError(
                    f"database user_version 1 table {table_name} has noncanonical columns"
                )

        invalid_attempt_number = connection.execute(
            "SELECT 1 FROM execution_attempts "
            "WHERE typeof(attempt_number) != 'integer' OR attempt_number < 1 LIMIT 1"
        ).fetchone()
        if invalid_attempt_number is not None:
            raise MigrationError(
                "database user_version 1 execution_attempts has a noncanonical attempt_number"
            )

        for table_name, primary_key in primary_key_columns.items():
            rows = connection.execute(f'PRAGMA table_info("{table_name}")').fetchall()
            primary_keys = [str(row[1]) for row in rows if int(row[5]) == 1]
            if primary_keys != [primary_key]:
                raise MigrationError(
                    f"database user_version 1 table {table_name} has incompatible primary key"
                )

        required_indexes = {
            "experiments": {
                "idx_experiments_status_created": (
                    "status",
                    "created_at_ms",
                    "experiment_id",
                ),
                "idx_experiments_status_updated": ("status", "updated_at_ms"),
            },
            "artifact_bundles": {
                "idx_artifact_bundles_state": ("bundle_state", "created_at_ms"),
            },
            "execution_attempts": {
                "idx_execution_attempts_experiment_state": (
                    "experiment_id",
                    "attempt_state",
                ),
                "idx_execution_attempts_owner": ("owner_instance_id", "attempt_state"),
            },
        }
        for table_name, expected_indexes in required_indexes.items():
            for index_name, columns in expected_indexes.items():
                _require_index(connection, table_name, index_name, columns)

        if not _has_unique_index(connection, "artifact_bundles", ("experiment_id",)):
            raise MigrationError(
                "database user_version 1 artifact_bundles has no unique experiment index"
            )

        v1_foreign_keys = {
            "experiments": set(),
            "artifact_bundles": {
                (
                    "experiments",
                    (("experiment_id", "experiment_id"),),
                    "NO ACTION",
                    "RESTRICT",
                    "NONE",
                )
            },
            "execution_attempts": {
                (
                    "experiments",
                    (("experiment_id", "experiment_id"),),
                    "NO ACTION",
                    "RESTRICT",
                    "NONE",
                )
            },
        }
        for table_name, foreign_keys in v1_foreign_keys.items():
            _validate_exact_foreign_keys(connection, table_name, foreign_keys)

        attempt_unique = False
        for index_row in connection.execute(
            'PRAGMA index_list("execution_attempts")'
        ).fetchall():
            if int(index_row[2]) == 1 and not bool(index_row[4]):
                index_name = str(index_row[1])
                indexed_columns = [
                    str(row[2])
                    for row in connection.execute(
                        f'PRAGMA index_info("{index_name}")'
                    ).fetchall()
                ]
                if indexed_columns == ["experiment_id", "attempt_number"]:
                    attempt_unique = True
        if not attempt_unique:
            raise MigrationError(
                "database user_version 1 execution_attempts lacks the unique attempt constraint"
            )

        for table_name in required_tables:
            schema_row = connection.execute(
                "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?",
                (table_name,),
            ).fetchone()
            if schema_row is None:
                raise MigrationError(
                    f"database user_version 1 is missing table definition {table_name}"
                )
            normalized = _normalize_schema_sql(str(schema_row[0]))
            if table_name == "experiments":
                if "status in" not in normalized or "workflow in" not in normalized:
                    raise MigrationError(
                        "database user_version 1 experiments is missing required state/workflow checks"
                    )
                if (
                    "run_count >= 1" not in normalized
                    or "run_index <= run_count" not in normalized
                ):
                    raise MigrationError(
                        "database user_version 1 experiments is missing progress checks"
                    )
            elif table_name == "artifact_bundles":
                if "bundle_state in" not in normalized:
                    raise MigrationError(
                        "database user_version 1 artifact_bundles is missing bundle-state checks"
                    )
            elif table_name == "execution_attempts":
                if "attempt_state in" not in normalized:
                    raise MigrationError(
                        "database user_version 1 execution_attempts is missing attempt-state checks"
                    )
        _validate_foreign_key_integrity(connection)
        return

    if user_version == 2:
        _validate_version_two_schema(connection, user_tables)
        _validate_foreign_key_integrity(connection)
        return

    raise MigrationError(f"unsupported database schema version {user_version}")


def _filetime_to_text(value: int) -> str:
    """Encode an unsigned native FILETIME as canonical 16-character hex text."""
    if type(value) is not int or value < 0 or value > 0xFFFFFFFFFFFFFFFF:
        raise ValueError("FILETIME must be an unsigned 64-bit integer")
    return f"{value:016X}"


def _filetime_from_text(value: str) -> int:
    """Decode only canonical uppercase FILETIME text without precision loss."""
    if not isinstance(value, str) or len(value) != 16:
        raise ValueError(
            "FILETIME text must contain exactly 16 uppercase hexadecimal characters"
        )
    if any(character not in "0123456789ABCDEF" for character in value):
        raise ValueError(
            "FILETIME text must contain exactly 16 uppercase hexadecimal characters"
        )
    return int(value, 16)


def _normalize_sql_preserving_literals(sql: str) -> str:
    """Normalize SQL keywords/whitespace while preserving quoted contents."""
    result: list[str] = []
    quote_end: str | None = None
    pending_space = False
    index = 0
    while index < len(sql):
        character = sql[index]
        if quote_end is not None:
            result.append(character)
            if character == quote_end:
                if index + 1 < len(sql) and sql[index + 1] == quote_end:
                    result.append(sql[index + 1])
                    index += 2
                    continue
                quote_end = None
            index += 1
            continue
        if character in "'\"`[":
            if pending_space and result:
                result.append(" ")
            pending_space = False
            quote_end = "]" if character == "[" else character
            result.append(character)
        elif character.isspace():
            pending_space = True
        else:
            if pending_space and result:
                result.append(" ")
            pending_space = False
            result.append(character.lower())
        index += 1
    return "".join(result).strip().rstrip(";").rstrip()


def _skip_sql_quoted(sql: str, start: int) -> int:
    """Return the position after a single-, double-, backtick-, or bracket-quoted token."""
    opening = sql[start]
    closing = "]" if opening == "[" else opening
    cursor = start + 1
    while cursor < len(sql):
        if sql[cursor] == closing:
            if cursor + 1 < len(sql) and sql[cursor + 1] == closing:
                cursor += 2
                continue
            return cursor + 1
        cursor += 1
    return len(sql)


def _strip_sql_comments(sql: str) -> str:
    """Replace SQL comments with whitespace while preserving quoted text."""
    result: list[str] = []
    index = 0
    while index < len(sql):
        if sql[index] in "'\"`[":
            end = _skip_sql_quoted(sql, index)
            result.append(sql[index:end])
            index = end
            continue
        if sql.startswith("--", index):
            end = sql.find("\n", index + 2)
            if end < 0:
                result.append(" ")
                break
            result.extend((" ", "\n"))
            index = end + 1
            continue
        if sql.startswith("/*", index):
            end = sql.find("*/", index + 2)
            if end < 0:
                result.append(" ")
                break
            comment = sql[index : end + 2]
            result.append("\n" if "\n" in comment else " ")
            index = end + 2
            continue
        result.append(sql[index])
        index += 1
    return "".join(result)


def _extract_check_expressions(sql: str) -> set[str]:
    """Extract actual CHECK expressions while ignoring SQL comments and quoted tokens."""
    sql = _strip_sql_comments(sql)
    expressions: set[str] = set()
    index = 0
    while index < len(sql):
        if sql[index] in "'\"`[":
            index = _skip_sql_quoted(sql, index)
            continue
        if sql[index : index + 5].upper() != "CHECK":
            index += 1
            continue
        before_ok = index == 0 or not (
            sql[index - 1].isalnum() or sql[index - 1] == "_"
        )
        after = index + 5
        after_ok = after == len(sql) or not (sql[after].isalnum() or sql[after] == "_")
        if not before_ok or not after_ok:
            index += 5
            continue
        while after < len(sql) and sql[after].isspace():
            after += 1
        if after >= len(sql) or sql[after] != "(":
            index += 5
            continue
        start = after + 1
        depth = 1
        cursor = start
        while cursor < len(sql) and depth:
            character = sql[cursor]
            if character in "'\"`[":
                cursor = _skip_sql_quoted(sql, cursor)
                continue
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
            cursor += 1
        if depth:
            raise MigrationError("schema contains an unterminated CHECK expression")
        expressions.add(_normalize_sql_preserving_literals(sql[start : cursor - 1]))
        index = cursor
    return expressions


def _table_sql(connection: sqlite3.Connection, table_name: str) -> str:
    row = connection.execute(
        "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (table_name,)
    ).fetchone()
    if row is None or row[0] is None:
        raise MigrationError(
            f"database schema is missing table definition {table_name}"
        )
    return str(row[0])


def _read_sql_identifier(sql: str, start: int) -> tuple[str, int] | None:
    """Read one SQL identifier token, including SQLite's quoted forms."""
    while start < len(sql) and sql[start].isspace():
        start += 1
    if start >= len(sql) or sql[start] == "'":
        return None

    opening = sql[start]
    if opening in '"`[':
        closing = "]" if opening == "[" else opening
        end = _skip_sql_quoted(sql, start)
        if end <= start + 1 or sql[end - 1] != closing:
            return None
        value = sql[start + 1 : end - 1]
        if opening == "[":
            value = value.replace("]]", "]")
        else:
            value = value.replace(closing * 2, closing)
        return value, end

    end = start
    while end < len(sql) and (
        sql[end].isalnum() or sql[end] in "_$" or ord(sql[end]) >= 128
    ):
        end += 1
    if end == start:
        return None
    return sql[start:end], end


def _table_definition_segments(sql: str) -> tuple[str, ...]:
    """Split CREATE TABLE body items while respecting comments, quoting, and nesting."""
    sql = _strip_sql_comments(sql)
    cursor = 0
    opening = -1
    while cursor < len(sql):
        if sql[cursor] in "'\"`[":
            cursor = _skip_sql_quoted(sql, cursor)
            continue
        if sql[cursor] == "(":
            opening = cursor
            break
        cursor += 1
    if opening < 0:
        return ()

    segments: list[str] = []
    start = opening + 1
    depth = 1
    cursor = start
    while cursor < len(sql):
        character = sql[cursor]
        if character in "'\"`[":
            cursor = _skip_sql_quoted(sql, cursor)
            continue
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
            if depth == 0:
                segments.append(sql[start:cursor])
                return tuple(segments)
        elif character == "," and depth == 1:
            segments.append(sql[start:cursor])
            start = cursor + 1
        cursor += 1
    return ()


def _declared_column_collation(sql: str, column_name: str) -> str | None:
    """Find a column's actual top-level COLLATE clause, ignoring comments and nested expressions."""
    for segment in _table_definition_segments(sql):
        first = _read_sql_identifier(segment, 0)
        if first is None or first[0].casefold() != column_name.casefold():
            continue

        cursor = first[1]
        depth = 0
        collations: list[str] = []
        while cursor < len(segment):
            character = segment[cursor]
            if character in "'\"`[":
                cursor = _skip_sql_quoted(segment, cursor)
                continue
            if character == "(":
                depth += 1
                cursor += 1
                continue
            if character == ")":
                depth -= 1
                cursor += 1
                continue
            if depth == 0:
                token = _read_sql_identifier(segment, cursor)
                if token is not None:
                    if token[0].casefold() == "collate":
                        collation = _read_sql_identifier(segment, token[1])
                        if collation is None:
                            return None
                        collations.append(collation[0].upper())
                        cursor = collation[1]
                        continue
                    cursor = token[1]
                    continue
            cursor += 1
        return collations[0] if len(collations) == 1 else None
    return None


def _require_index_collations(
    connection: sqlite3.Connection, index_name: str, collations: tuple[str, ...]
) -> None:
    escaped_name = index_name.replace('"', '""')
    rows = connection.execute(f'PRAGMA index_xinfo("{escaped_name}")').fetchall()
    key_rows = [row for row in rows if int(row[5]) == 1]
    actual = tuple(str(row[4]).upper() for row in key_rows)
    if actual != collations:
        raise MigrationError(
            f"database schema index {index_name} has incompatible collations"
        )


def _require_checks(
    connection: sqlite3.Connection, table_name: str, expected: set[str]
) -> None:
    actual = _extract_check_expressions(_table_sql(connection, table_name))
    normalized_expected = {
        _normalize_sql_preserving_literals(item) for item in expected
    }
    missing = normalized_expected - actual
    if missing:
        details = sorted(missing)[0]
        raise MigrationError(
            f"database user_version 2 table {table_name} is missing required CHECK constraints: {details}"
        )


def _foreign_key_groups(connection: sqlite3.Connection, table_name: str) -> set[tuple]:
    rows = connection.execute(f'PRAGMA foreign_key_list("{table_name}")').fetchall()
    grouped: dict[int, list[tuple]] = {}
    for row in rows:
        grouped.setdefault(int(row[0]), []).append(row)
    result: set[tuple] = set()
    for foreign_key_rows in grouped.values():
        ordered = sorted(foreign_key_rows, key=lambda row: int(row[1]))
        first = ordered[0]
        result.add(
            (
                str(first[2]),
                tuple((str(row[3]), str(row[4])) for row in ordered),
                str(first[5]).upper(),
                str(first[6]).upper(),
                str(first[7]).upper(),
            )
        )
    return result


def _validate_foreign_key_integrity(connection: sqlite3.Connection) -> None:
    violations = connection.execute("PRAGMA foreign_key_check").fetchall()
    if violations:
        raise MigrationError("database contains foreign-key violations")


def _validate_exact_foreign_keys(
    connection: sqlite3.Connection, table_name: str, expected: set[tuple]
) -> None:
    if _foreign_key_groups(connection, table_name) != expected:
        raise MigrationError(
            f"database user_version schema has incompatible foreign-key mappings for {table_name}"
        )


def _require_index(
    connection: sqlite3.Connection,
    table_name: str,
    index_name: str,
    columns: tuple[str, ...],
    *,
    unique: bool = False,
) -> None:
    indexes = connection.execute(f'PRAGMA index_list("{table_name}")').fetchall()
    row = next((item for item in indexes if str(item[1]) == index_name), None)
    if row is None or bool(row[2]) != unique or bool(row[4]):
        raise MigrationError(
            f"database schema is missing or has an incompatible index {index_name}"
        )
    actual_columns = tuple(
        str(item[2])
        for item in connection.execute(f'PRAGMA index_info("{index_name}")').fetchall()
    )
    if actual_columns != columns:
        raise MigrationError(
            f"database schema index {index_name} has incompatible columns"
        )


def _has_unique_index(
    connection: sqlite3.Connection, table_name: str, columns: tuple[str, ...]
) -> bool:
    for row in connection.execute(f'PRAGMA index_list("{table_name}")').fetchall():
        if int(row[2]) != 1 or bool(row[4]):
            continue
        name = str(row[1]).replace('"', '""')
        actual = tuple(
            str(item[2])
            for item in connection.execute(f'PRAGMA index_info("{name}")').fetchall()
        )
        if actual == columns:
            return True
    return False


def _validate_version_two_schema(
    connection: sqlite3.Connection, user_tables: set[str]
) -> None:
    required_tables = {
        "experiments",
        "artifact_bundles",
        "execution_attempts",
        "artifact_files",
        "recovery_events",
    }
    if not required_tables.issubset(user_tables):
        missing = sorted(required_tables - user_tables)
        raise MigrationError(
            f"database user_version 2 is missing required tables: {', '.join(missing)}"
        )

    required_columns = {
        "experiments": {
            "experiment_id": ("TEXT", 1),
            "status": ("TEXT", 1),
            "workflow": ("TEXT", 1),
            "manifest_json": ("TEXT", 1),
            "manifest_sha256": ("TEXT", 1),
            "created_at_ms": ("INTEGER", 1),
            "updated_at_ms": ("INTEGER", 1),
            "started_at_ms": ("INTEGER", 0),
            "finished_at_ms": ("INTEGER", 0),
            "cancel_requested_at_ms": ("INTEGER", 0),
            "timed_out_at_ms": ("INTEGER", 0),
            "interrupted_at_ms": ("INTEGER", 0),
            "run_index": ("INTEGER", 1),
            "run_count": ("INTEGER", 1),
            "safe_error_code": ("TEXT", 0),
            "safe_error_summary": ("TEXT", 0),
            "recovery_reason_code": ("TEXT", 0),
        },
        "artifact_bundles": {
            "artifact_id": ("TEXT", 1),
            "experiment_id": ("TEXT", 1),
            "attempt_id": ("TEXT", 0),
            "relative_path": ("TEXT", 1),
            "bundle_state": ("TEXT", 1),
            "bundle_manifest_sha256": ("TEXT", 0),
            "created_at_ms": ("INTEGER", 1),
            "published_at_ms": ("INTEGER", 0),
        },
        "execution_attempts": {
            "attempt_id": ("TEXT", 1),
            "experiment_id": ("TEXT", 1),
            "attempt_number": ("INTEGER", 1),
            "owner_instance_id": ("TEXT", 1),
            "process_id": ("INTEGER", 0),
            "process_started_at_ms": ("INTEGER", 0),
            "attempt_state": ("TEXT", 1),
            "claimed_at_ms": ("INTEGER", 0),
            "heartbeat_at_ms": ("INTEGER", 0),
            "ended_at_ms": ("INTEGER", 0),
            "process_creation_filetime": ("TEXT", 0),
            "process_creation_observed_at_ms": ("INTEGER", 0),
            "creation_outcome": ("TEXT", 0),
            "launch_failure_code": ("TEXT", 0),
            "launch_failure_evidence_ref": ("TEXT", 0),
            "wait_outcome": ("TEXT", 0),
            "exit_code": ("INTEGER", 0),
            "direct_exit_observed_at_ms": ("INTEGER", 0),
            "job_assignment_state": ("TEXT", 0),
            "job_assignment_observed_at_ms": ("INTEGER", 0),
            "job_active_process_count": ("INTEGER", 0),
            "job_active_process_observed_at_ms": ("INTEGER", 0),
            "cancel_requested_at_ms": ("INTEGER", 0),
            "cancel_delivery_state": ("TEXT", 0),
            "cancel_delivery_observed_at_ms": ("INTEGER", 0),
            "handle_cleanup_state": ("TEXT", 0),
            "handle_cleanup_observed_at_ms": ("INTEGER", 0),
            "updated_at_ms": ("INTEGER", 0),
        },
        "artifact_files": {
            "artifact_file_id": ("TEXT", 1),
            "bundle_id": ("TEXT", 1),
            "relative_path": ("TEXT", 1),
            "file_role": ("TEXT", 1),
            "size_bytes": ("INTEGER", 1),
            "digest_algorithm": ("TEXT", 1),
            "digest_hex": ("TEXT", 1),
            "validation_state": ("TEXT", 1),
            "observed_at_ms": ("INTEGER", 1),
        },
        "recovery_events": {
            "recovery_event_id": ("TEXT", 1),
            "experiment_id": ("TEXT", 1),
            "attempt_id": ("TEXT", 0),
            "bundle_id": ("TEXT", 0),
            "previous_recovery_classification": ("TEXT", 0),
            "new_recovery_classification": ("TEXT", 1),
            "previous_belief_ref": ("TEXT", 0),
            "new_evidence_ref": ("TEXT", 1),
            "corrected_entity": ("TEXT", 1),
            "corrected_state": ("TEXT", 0),
            "subsystem_actor": ("TEXT", 1),
            "reason_code": ("TEXT", 1),
            "observed_at_ms": ("INTEGER", 1),
        },
    }
    primary_keys = {
        "experiments": "experiment_id",
        "artifact_bundles": "artifact_id",
        "execution_attempts": "attempt_id",
        "artifact_files": "artifact_file_id",
        "recovery_events": "recovery_event_id",
    }
    for table_name, columns in required_columns.items():
        actual = _table_columns(connection, table_name)
        for column_name, (expected_type, expected_not_null) in columns.items():
            if column_name not in actual:
                raise MigrationError(
                    f"database user_version 2 table {table_name} is missing column {column_name}"
                )
            actual_type, actual_not_null = actual[column_name]
            is_primary_key = primary_keys[table_name] == column_name
            if actual_type != expected_type or (
                not is_primary_key and actual_not_null != expected_not_null
            ):
                raise MigrationError(
                    f"database user_version 2 table {table_name} column {column_name} has incompatible type or nullability"
                )
        rows = connection.execute(f'PRAGMA table_info("{table_name}")').fetchall()
        actual_primary_keys = [str(row[1]) for row in rows if int(row[5]) == 1]
        if actual_primary_keys != [primary_keys[table_name]]:
            raise MigrationError(
                f"database user_version 2 table {table_name} has incompatible primary key"
            )

    check_contracts = {
        "experiments": {
            f"experiment_id GLOB '{_UUID4_GLOB}'",
            "status IN ('queued', 'running', 'cancel_requested', 'completed', 'failed', 'cancelled', 'timed_out', 'interrupted')",
            "workflow IN ('base_grid', 'specialty_grid', 'repositioning_grid')",
            "length(manifest_json) > 0",
            "length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'",
            "created_at_ms >= 0",
            "updated_at_ms >= 0 AND updated_at_ms >= created_at_ms",
            "started_at_ms IS NULL OR started_at_ms >= 0",
            "finished_at_ms IS NULL OR (finished_at_ms >= 0 AND finished_at_ms >= created_at_ms AND (started_at_ms IS NULL OR finished_at_ms >= started_at_ms))",
            "cancel_requested_at_ms IS NULL OR cancel_requested_at_ms >= 0",
            "timed_out_at_ms IS NULL OR timed_out_at_ms >= 0",
            "interrupted_at_ms IS NULL OR interrupted_at_ms >= 0",
            "run_count >= 1",
            "run_index >= 0 AND run_index <= run_count",
            "safe_error_code IS NULL OR length(safe_error_code) BETWEEN 1 AND 128",
            "safe_error_summary IS NULL OR length(safe_error_summary) BETWEEN 1 AND 1024",
            "recovery_reason_code IS NULL OR length(recovery_reason_code) BETWEEN 1 AND 128",
        },
        "execution_attempts": {
            f"typeof(attempt_id) = 'text' AND attempt_id GLOB '{_UUID4_GLOB}'",
            "typeof(experiment_id) = 'text'",
            "attempt_number >= 1",
            "typeof(owner_instance_id) = 'text' AND length(owner_instance_id) > 0",
            "typeof(attempt_state) = 'text' AND attempt_state IN ('claimed', 'running', 'launch_failed', 'stopped', 'unknown')",
            "process_id IS NULL OR process_id >= 1",
            "process_started_at_ms IS NULL OR process_started_at_ms >= 0",
            "claimed_at_ms IS NULL OR claimed_at_ms >= 0",
            "heartbeat_at_ms IS NULL OR heartbeat_at_ms >= 0",
            "ended_at_ms IS NULL OR ended_at_ms >= 0",
            "process_creation_filetime IS NULL OR (typeof(process_creation_filetime) = 'text' AND length(process_creation_filetime) = 16 AND process_creation_filetime NOT GLOB '*[^0-9A-F]*')",
            "process_creation_observed_at_ms IS NULL OR (typeof(process_creation_observed_at_ms) = 'integer' AND process_creation_observed_at_ms >= 0)",
            "creation_outcome IS NULL OR (typeof(creation_outcome) = 'text' AND creation_outcome IN ('not_attempted', 'created', 'proven_no_child', 'unknown'))",
            "launch_failure_code IS NULL OR (typeof(launch_failure_code) = 'text' AND length(launch_failure_code) BETWEEN 1 AND 128)",
            "launch_failure_evidence_ref IS NULL OR (typeof(launch_failure_evidence_ref) = 'text' AND length(launch_failure_evidence_ref) BETWEEN 1 AND 512)",
            "creation_outcome IS NULL OR creation_outcome != 'created' OR (process_id IS NOT NULL AND process_creation_filetime IS NOT NULL AND process_creation_observed_at_ms IS NOT NULL)",
            "creation_outcome IS NULL OR creation_outcome != 'proven_no_child' OR (process_id IS NULL AND process_creation_filetime IS NULL AND process_creation_observed_at_ms IS NOT NULL AND launch_failure_code IS NOT NULL AND launch_failure_evidence_ref IS NOT NULL)",
            "attempt_state != 'launch_failed' OR (creation_outcome IS 'proven_no_child' AND launch_failure_code IS NOT NULL AND launch_failure_evidence_ref IS NOT NULL)",
            "wait_outcome IS NULL OR (typeof(wait_outcome) = 'text' AND wait_outcome IN ('not_waited', 'exited', 'timed_out', 'failed', 'unknown'))",
            "exit_code IS NULL OR (typeof(exit_code) = 'integer' AND exit_code BETWEEN 0 AND 4294967295)",
            "exit_code IS NULL OR (wait_outcome = 'exited' AND direct_exit_observed_at_ms IS NOT NULL)",
            "direct_exit_observed_at_ms IS NULL OR wait_outcome = 'exited'",
            "direct_exit_observed_at_ms IS NULL OR (typeof(direct_exit_observed_at_ms) = 'integer' AND direct_exit_observed_at_ms >= 0)",
            "job_assignment_state IS NULL OR (typeof(job_assignment_state) = 'text' AND job_assignment_state IN ('pending', 'assigned', 'ambiguous', 'unavailable'))",
            "job_assignment_observed_at_ms IS NULL OR (typeof(job_assignment_observed_at_ms) = 'integer' AND job_assignment_observed_at_ms >= 0)",
            "job_assignment_observed_at_ms IS NULL OR job_assignment_state IS NOT NULL",
            "job_assignment_state IS NULL OR job_assignment_state = 'pending' OR job_assignment_observed_at_ms IS NOT NULL",
            "job_active_process_count IS NULL OR (typeof(job_active_process_count) = 'integer' AND job_active_process_count >= 0)",
            "job_active_process_observed_at_ms IS NULL OR (typeof(job_active_process_observed_at_ms) = 'integer' AND job_active_process_observed_at_ms >= 0)",
            "(job_active_process_count IS NULL) = (job_active_process_observed_at_ms IS NULL)",
            "cancel_requested_at_ms IS NULL OR (typeof(cancel_requested_at_ms) = 'integer' AND cancel_requested_at_ms >= 0)",
            "cancel_delivery_state IS NULL OR (typeof(cancel_delivery_state) = 'text' AND cancel_delivery_state IN ('not_requested', 'requested', 'delivered', 'failed', 'unknown'))",
            "cancel_delivery_observed_at_ms IS NULL OR (typeof(cancel_delivery_observed_at_ms) = 'integer' AND cancel_delivery_observed_at_ms >= 0)",
            "handle_cleanup_state IS NULL OR (typeof(handle_cleanup_state) = 'text' AND handle_cleanup_state IN ('pending', 'succeeded', 'failed', 'unknown'))",
            "handle_cleanup_observed_at_ms IS NULL OR (typeof(handle_cleanup_observed_at_ms) = 'integer' AND handle_cleanup_observed_at_ms >= 0)",
            "handle_cleanup_observed_at_ms IS NULL OR handle_cleanup_state IS NOT NULL",
            "updated_at_ms IS NULL OR (typeof(updated_at_ms) = 'integer' AND updated_at_ms >= 0)",
            "cancel_delivery_state IS NULL OR cancel_delivery_state != 'not_requested' OR cancel_requested_at_ms IS NULL",
            "cancel_delivery_state IS NULL OR cancel_delivery_state NOT IN ('requested', 'delivered', 'failed') OR cancel_requested_at_ms IS NOT NULL",
            "cancel_delivery_state IS NULL OR cancel_delivery_state NOT IN ('delivered', 'failed') OR cancel_delivery_observed_at_ms IS NOT NULL",
            "cancel_delivery_observed_at_ms IS NULL OR cancel_delivery_state IN ('delivered', 'failed', 'unknown')",
            "handle_cleanup_state IS NULL OR handle_cleanup_state = 'pending' OR handle_cleanup_observed_at_ms IS NOT NULL",
        },
        "artifact_bundles": {
            f"typeof(artifact_id) = 'text' AND artifact_id GLOB '{_UUID4_GLOB}'",
            "typeof(experiment_id) = 'text'",
            "attempt_id IS NULL OR typeof(attempt_id) = 'text'",
            "typeof(relative_path) = 'text' AND length(relative_path) > 0 AND relative_path NOT GLOB '/*' AND relative_path NOT GLOB '*\\\\..*'",
            "typeof(bundle_state) = 'text' AND bundle_state IN ('staging', 'validating', 'published', 'incomplete', 'unresolved')",
            "bundle_manifest_sha256 IS NULL OR (typeof(bundle_manifest_sha256) = 'text' AND length(bundle_manifest_sha256) = 64 AND bundle_manifest_sha256 NOT GLOB '*[^0-9a-f]*')",
            "typeof(created_at_ms) = 'integer' AND created_at_ms >= 0",
            "published_at_ms IS NULL OR (typeof(published_at_ms) = 'integer' AND published_at_ms >= 0)",
            "attempt_id IS NULL OR bundle_state != 'published' OR published_at_ms IS NOT NULL",
        },
        "artifact_files": {
            f"typeof(artifact_file_id) = 'text' AND artifact_file_id GLOB '{_UUID4_GLOB}'",
            "typeof(bundle_id) = 'text'",
            "typeof(file_role) = 'text' AND file_role IN ('experiment_manifest', 'generation_jsonl', 'records_jsonl', 'status', 'paired_sidecar')",
            "typeof(size_bytes) = 'integer' AND size_bytes >= 0",
            "typeof(digest_algorithm) = 'text' AND digest_algorithm = 'sha256'",
            "typeof(digest_hex) = 'text' AND length(digest_hex) = 64 AND digest_hex NOT GLOB '*[^0-9a-f]*'",
            "typeof(validation_state) = 'text' AND validation_state IN ('pending', 'valid', 'invalid', 'unknown')",
            "typeof(observed_at_ms) = 'integer' AND observed_at_ms >= 0",
            "typeof(relative_path) = 'text' AND length(relative_path) > 0 AND relative_path NOT GLOB '/*' AND relative_path NOT GLOB '[A-Za-z]:*' AND instr(relative_path, char(92)) = 0 AND relative_path NOT GLOB '*/' AND relative_path != '.' AND relative_path != '..' AND relative_path NOT GLOB './*' AND relative_path NOT GLOB '../*' AND relative_path NOT GLOB '*/./*' AND relative_path NOT GLOB '*/../*' AND relative_path NOT GLOB '*/.' AND relative_path NOT GLOB '*/..'",
        },
        "recovery_events": {
            f"typeof(recovery_event_id) = 'text' AND recovery_event_id GLOB '{_UUID4_GLOB}'",
            "typeof(experiment_id) = 'text'",
            "attempt_id IS NULL OR typeof(attempt_id) = 'text'",
            "bundle_id IS NULL OR typeof(bundle_id) = 'text'",
            "previous_recovery_classification IS NULL OR (typeof(previous_recovery_classification) = 'text' AND length(previous_recovery_classification) BETWEEN 1 AND 128)",
            "typeof(new_recovery_classification) = 'text' AND length(new_recovery_classification) BETWEEN 1 AND 128",
            "previous_belief_ref IS NULL OR (typeof(previous_belief_ref) = 'text' AND length(previous_belief_ref) BETWEEN 1 AND 1024)",
            "typeof(new_evidence_ref) = 'text' AND length(new_evidence_ref) BETWEEN 1 AND 1024",
            "typeof(corrected_entity) = 'text' AND corrected_entity IN ('experiment', 'attempt', 'bundle', 'publication', 'process')",
            "corrected_state IS NULL OR (typeof(corrected_state) = 'text' AND length(corrected_state) BETWEEN 1 AND 128)",
            "typeof(subsystem_actor) = 'text' AND length(subsystem_actor) BETWEEN 1 AND 128",
            "typeof(reason_code) = 'text' AND length(reason_code) BETWEEN 1 AND 128",
            "typeof(observed_at_ms) = 'integer' AND observed_at_ms >= 0",
        },
    }
    for table_name, checks in check_contracts.items():
        _require_checks(connection, table_name, checks)

    invalid_attempt_number = connection.execute(
        "SELECT 1 FROM execution_attempts "
        "WHERE typeof(attempt_number) != 'integer' OR attempt_number < 1 LIMIT 1"
    ).fetchone()
    if invalid_attempt_number is not None:
        raise MigrationError(
            "database user_version 2 has a noncanonical attempt_number"
        )

    attempt_sql = _table_sql(connection, "execution_attempts")
    if _declared_column_collation(attempt_sql, "process_creation_filetime") != "BINARY":
        raise MigrationError(
            "database user_version 2 FILETIME column lacks BINARY collation"
        )

    required_indexes = {
        (
            "experiments",
            "idx_experiments_status_created",
            ("status", "created_at_ms", "experiment_id"),
            False,
        ),
        (
            "experiments",
            "idx_experiments_status_updated",
            ("status", "updated_at_ms"),
            False,
        ),
        (
            "execution_attempts",
            "idx_execution_attempts_experiment_state",
            ("experiment_id", "attempt_state"),
            False,
        ),
        (
            "execution_attempts",
            "idx_execution_attempts_owner",
            ("owner_instance_id", "attempt_state"),
            False,
        ),
        (
            "execution_attempts",
            "idx_execution_attempts_process_filetime",
            ("process_creation_filetime", "attempt_id"),
            False,
        ),
        (
            "artifact_bundles",
            "idx_artifact_bundles_state",
            ("bundle_state", "created_at_ms"),
            False,
        ),
        (
            "artifact_bundles",
            "idx_artifact_bundles_experiment_artifact",
            ("experiment_id", "artifact_id"),
            True,
        ),
        (
            "artifact_files",
            "idx_artifact_files_bundle_path",
            ("bundle_id", "relative_path"),
            False,
        ),
        (
            "recovery_events",
            "idx_recovery_events_experiment",
            ("experiment_id", "observed_at_ms"),
            False,
        ),
        (
            "recovery_events",
            "idx_recovery_events_attempt",
            ("attempt_id", "observed_at_ms"),
            False,
        ),
        (
            "recovery_events",
            "idx_recovery_events_bundle",
            ("bundle_id", "observed_at_ms"),
            False,
        ),
    }
    for table_name, index_name, columns, unique in required_indexes:
        _require_index(connection, table_name, index_name, columns, unique=unique)
    _require_index_collations(
        connection,
        "idx_execution_attempts_process_filetime",
        ("BINARY", "BINARY"),
    )

    unique_contracts = {
        "execution_attempts": {
            ("experiment_id", "attempt_number"),
            ("experiment_id", "attempt_id"),
        },
        "artifact_bundles": {("experiment_id", "attempt_id")},
        "artifact_files": {("bundle_id", "relative_path")},
    }
    for table_name, column_sets in unique_contracts.items():
        for columns in column_sets:
            if not _has_unique_index(connection, table_name, columns):
                raise MigrationError(
                    f"database user_version 2 table {table_name} lacks a required unique key"
                )

    expected_fks = {
        "execution_attempts": {
            (
                "experiments",
                (("experiment_id", "experiment_id"),),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            )
        },
        "artifact_bundles": {
            (
                "experiments",
                (("experiment_id", "experiment_id"),),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            ),
            (
                "execution_attempts",
                (("experiment_id", "experiment_id"), ("attempt_id", "attempt_id")),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            ),
        },
        "artifact_files": {
            (
                "artifact_bundles",
                (("bundle_id", "artifact_id"),),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            )
        },
        "recovery_events": {
            (
                "experiments",
                (("experiment_id", "experiment_id"),),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            ),
            (
                "execution_attempts",
                (("experiment_id", "experiment_id"), ("attempt_id", "attempt_id")),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            ),
            (
                "artifact_bundles",
                (("experiment_id", "experiment_id"), ("bundle_id", "artifact_id")),
                "NO ACTION",
                "RESTRICT",
                "NONE",
            ),
        },
    }
    for table_name, foreign_keys in expected_fks.items():
        _validate_exact_foreign_keys(connection, table_name, foreign_keys)

    required_triggers = {
        "trg_execution_attempts_evidence_insert": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_execution_attempts_evidence_insert BEFORE INSERT ON execution_attempts WHEN (NEW.attempt_state = 'running' AND (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR NEW.process_creation_filetime IS NULL OR NEW.process_creation_observed_at_ms IS NULL)) OR (NEW.attempt_state = 'stopped' AND (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR NEW.process_creation_filetime IS NULL OR NEW.wait_outcome IS NOT 'exited' OR NEW.exit_code IS NULL OR NEW.direct_exit_observed_at_ms IS NULL)) BEGIN SELECT RAISE(ABORT, 'attempt state requires its independent evidence'); END"
        ),
        "trg_execution_attempts_evidence_update": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_execution_attempts_evidence_update BEFORE UPDATE OF attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms, wait_outcome, exit_code, direct_exit_observed_at_ms ON execution_attempts WHEN (NEW.attempt_state = 'running' AND (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR NEW.process_creation_filetime IS NULL OR NEW.process_creation_observed_at_ms IS NULL)) OR (NEW.attempt_state = 'stopped' AND (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR NEW.process_creation_filetime IS NULL OR NEW.wait_outcome IS NOT 'exited' OR NEW.exit_code IS NULL OR NEW.direct_exit_observed_at_ms IS NULL)) BEGIN SELECT RAISE(ABORT, 'attempt state requires its independent evidence'); END"
        ),
        "trg_execution_attempts_numeric_insert": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_execution_attempts_numeric_insert BEFORE INSERT ON execution_attempts WHEN typeof(NEW.attempt_number) != 'integer' OR (NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer') OR (NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer') OR (NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer') OR (NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer') OR (NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer') BEGIN SELECT RAISE(ABORT, 'attempt numeric values must use INTEGER storage'); END"
        ),
        "trg_execution_attempts_numeric_update": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_execution_attempts_numeric_update BEFORE UPDATE ON execution_attempts "
            "WHEN typeof(NEW.attempt_number) != 'integer' "
            "OR ((NEW.process_id IS NOT OLD.process_id OR typeof(NEW.process_id) != typeof(OLD.process_id)) AND NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer') "
            "OR ((NEW.process_started_at_ms IS NOT OLD.process_started_at_ms OR typeof(NEW.process_started_at_ms) != typeof(OLD.process_started_at_ms)) AND NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer') "
            "OR ((NEW.claimed_at_ms IS NOT OLD.claimed_at_ms OR typeof(NEW.claimed_at_ms) != typeof(OLD.claimed_at_ms)) AND NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer') "
            "OR ((NEW.heartbeat_at_ms IS NOT OLD.heartbeat_at_ms OR typeof(NEW.heartbeat_at_ms) != typeof(OLD.heartbeat_at_ms)) AND NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer') "
            "OR ((NEW.ended_at_ms IS NOT OLD.ended_at_ms OR typeof(NEW.ended_at_ms) != typeof(OLD.ended_at_ms)) AND NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer') "
            "OR ( (NEW.attempt_state IS NOT OLD.attempt_state OR NEW.creation_outcome IS NOT OLD.creation_outcome OR NEW.process_creation_filetime IS NOT OLD.process_creation_filetime OR NEW.process_creation_observed_at_ms IS NOT OLD.process_creation_observed_at_ms OR NEW.wait_outcome IS NOT OLD.wait_outcome OR NEW.exit_code IS NOT OLD.exit_code OR NEW.direct_exit_observed_at_ms IS NOT OLD.direct_exit_observed_at_ms) AND ( (NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer') "
            "OR (NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer') "
            "OR (NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer') "
            "OR (NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer') "
            "OR (NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer')) ) "
            "BEGIN SELECT RAISE(ABORT, 'attempt numeric values must use INTEGER storage'); END"
        ),
        "trg_artifact_bundles_require_attempt_insert": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_artifact_bundles_require_attempt_insert BEFORE INSERT ON artifact_bundles WHEN NEW.attempt_id IS NULL BEGIN SELECT RAISE(ABORT, 'new artifact bundles require an execution attempt'); END"
        ),
        "trg_artifact_bundles_keep_attempt_update": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_artifact_bundles_keep_attempt_update BEFORE UPDATE OF attempt_id ON artifact_bundles WHEN OLD.attempt_id IS NOT NULL AND NEW.attempt_id IS NULL BEGIN SELECT RAISE(ABORT, 'attempt-owned artifact bundles cannot be unassigned'); END"
        ),
        "trg_artifact_bundles_publication_insert": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_artifact_bundles_publication_insert BEFORE INSERT ON artifact_bundles WHEN NEW.bundle_state = 'published' AND NEW.published_at_ms IS NULL BEGIN SELECT RAISE(ABORT, 'published bundles require publication timestamp'); END"
        ),
        "trg_artifact_bundles_publication_update": _normalize_sql_preserving_literals(
            "CREATE TRIGGER trg_artifact_bundles_publication_update BEFORE UPDATE OF attempt_id, bundle_state, published_at_ms ON artifact_bundles WHEN NEW.bundle_state = 'published' AND NEW.published_at_ms IS NULL AND NOT (OLD.attempt_id IS NULL AND OLD.bundle_state = 'published' AND OLD.published_at_ms IS NULL AND NEW.attempt_id IS NULL) BEGIN SELECT RAISE(ABORT, 'published bundles require publication timestamp'); END"
        ),
        "prevent_recovery_event_duplicate_insert": _normalize_sql_preserving_literals(
            "CREATE TRIGGER prevent_recovery_event_duplicate_insert BEFORE INSERT ON recovery_events WHEN EXISTS ( SELECT 1 FROM recovery_events WHERE recovery_event_id = NEW.recovery_event_id ) BEGIN SELECT RAISE(ABORT, 'recovery event IDs cannot be replaced'); END"
        ),
        "prevent_recovery_event_update": _normalize_sql_preserving_literals(
            "CREATE TRIGGER prevent_recovery_event_update BEFORE UPDATE ON recovery_events BEGIN SELECT RAISE(ABORT, 'recovery events are append-only'); END"
        ),
        "prevent_recovery_event_delete": _normalize_sql_preserving_literals(
            "CREATE TRIGGER prevent_recovery_event_delete BEFORE DELETE ON recovery_events BEGIN SELECT RAISE(ABORT, 'recovery events are append-only'); END"
        ),
    }
    expected_trigger_names = set(required_triggers)
    actual_trigger_names = {
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='trigger'"
        )
    }
    missing_triggers = sorted(expected_trigger_names - actual_trigger_names)
    unexpected_triggers = sorted(actual_trigger_names - expected_trigger_names)
    if missing_triggers or unexpected_triggers:
        details = [f"missing trigger {name}" for name in missing_triggers]
        details.extend(f"unexpected trigger {name}" for name in unexpected_triggers)
        raise MigrationError(
            "database user_version 2 has a noncanonical trigger inventory: "
            + ", ".join(details)
        )

    for trigger_name, expected_sql in required_triggers.items():
        row = connection.execute(
            "SELECT sql FROM sqlite_schema WHERE type='trigger' AND name=?",
            (trigger_name,),
        ).fetchone()
        actual_sql = (
            "" if row is None else _normalize_sql_preserving_literals(str(row[0]))
        )
        if actual_sql != expected_sql:
            mismatch_at = next(
                (
                    index
                    for index, (expected_char, actual_char) in enumerate(
                        zip(expected_sql, actual_sql, strict=False)
                    )
                    if expected_char != actual_char
                ),
                min(len(expected_sql), len(actual_sql)),
            )
            raise MigrationError(
                f"database user_version 2 is missing or has an incompatible trigger {trigger_name} "
                f"at normalized SQL offset {mismatch_at}: "
                f"expected {expected_sql[mismatch_at : mismatch_at + 96]!r}, "
                f"found {actual_sql[mismatch_at : mismatch_at + 96]!r}"
            )


def _has_unterminated_block_comment(text: str) -> bool:
    """Report whether text ends inside an unterminated SQL block comment."""
    index = 0
    in_single = False
    in_double = False
    in_line = False
    in_block = False

    while index < len(text):
        following = text[index : index + 2]
        if in_line:
            if text[index] == "\n":
                in_line = False
            index += 1
            continue
        if in_block:
            if following == "*/":
                in_block = False
                index += 2
            else:
                index += 1
            continue
        if not in_single and not in_double:
            if following == "--":
                in_line = True
                index += 2
                continue
            if following == "/*":
                in_block = True
                index += 2
                continue
        if text[index] == "'" and not in_double:
            if in_single and index + 1 < len(text) and text[index + 1] == "'":
                index += 2
                continue
            in_single = not in_single
        elif text[index] == '"' and not in_single:
            if in_double and index + 1 < len(text) and text[index + 1] == '"':
                index += 2
                continue
            in_double = not in_double
        index += 1

    return in_block


def _split_sql_statements(sql: str) -> tuple[str, ...]:
    """Split migration SQL using SQLite's complete_statement boundary rules.

    The cursor is extended one character at a time until SQLite considers the
    accumulated text a complete statement. This preserves semicolons in strings,
    comments, quoted identifiers, and trigger bodies; no executescript() is used.
    """
    if "\x00" in sql:
        raise MigrationError("migration SQL contains a NUL byte")

    statements: list[str] = []
    buffer = ""

    for character in sql:
        buffer += character
        if not character == ";":
            continue
        if sqlite3.complete_statement(buffer):
            statement = buffer.strip()
            if statement:
                statements.append(statement)
            buffer = ""

    remainder = buffer.strip()
    if remainder:
        if remainder.startswith("--"):
            return tuple(statements)
        if remainder.startswith("/*"):
            if _has_unterminated_block_comment(remainder):
                raise MigrationError(
                    "migration SQL contains an unterminated trailing block comment"
                )
            return tuple(statements)
        if _has_unterminated_block_comment(remainder):
            raise MigrationError(
                "migration SQL contains an unterminated trailing block comment"
            )
        if sqlite3.complete_statement(remainder):
            statements.append(remainder)
        else:
            raise MigrationError("migration SQL has an incomplete trailing statement")

    return tuple(statements)
