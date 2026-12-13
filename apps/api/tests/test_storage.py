"""Focused tests for the FairTriage SQLite storage foundation."""

import sqlite3
from pathlib import Path

import pytest

from fairtriage_api.settings import ApiSettings
from fairtriage_api.storage import (
    SCHEMA_VERSION,
    MigrationError,
    _extract_check_expressions,
    _filetime_from_text,
    _filetime_to_text,
    _has_unique_index,
    _split_sql_statements,
    _validate_database_schema,
    connection_factory,
    discover_migrations,
    initialize_database,
)


def _settings(tmp_path: Path, busy_timeout_ms: int = 5000) -> ApiSettings:
    return ApiSettings(
        database_path=tmp_path / "fairtriage.sqlite3",
        artifact_root=tmp_path / "artifacts",
        sqlite_busy_timeout_ms=busy_timeout_ms,
    )


def _insert_experiment(
    connection: sqlite3.Connection,
    experiment_id: str = "11111111-1111-4111-8111-111111111111",
) -> None:
    connection.execute(
        """
        INSERT INTO experiments (
            experiment_id, status, workflow, manifest_json, manifest_sha256,
            created_at_ms, updated_at_ms, run_index, run_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            experiment_id,
            "queued",
            "base_grid",
            '{"schema":"fairtriage.experiment","output":"server-owned"}',
            "0" * 64,
            1,
            1,
            0,
            1,
        ),
    )


def _insert_attempt(
    connection: sqlite3.Connection,
    attempt_id: str,
    experiment_id: str,
    attempt_number: int,
    state: str = "claimed",
) -> None:
    connection.execute(
        """
        INSERT INTO execution_attempts (
            attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state
        ) VALUES (?, ?, ?, 'test-owner', ?)
        """,
        (attempt_id, experiment_id, attempt_number, state),
    )


def _create_v1_database(
    settings: ApiSettings, migration_sql: str | None = None
) -> sqlite3.Connection:
    connection = sqlite3.connect(str(settings.database_path), isolation_level=None)
    connection.execute("PRAGMA foreign_keys = ON")
    if migration_sql is None:
        migration_path = (
            Path(__file__).resolve().parents[1]
            / "fairtriage_api"
            / "migrations"
            / "0001_initial.sql"
        )
        migration_sql = migration_path.read_text(encoding="utf-8")
    for statement in _split_sql_statements(migration_sql):
        connection.execute(statement)
    connection.execute("PRAGMA user_version = 1")
    return connection


def _v1_state_snapshot(connection: sqlite3.Connection) -> tuple:
    tables = [
        str(row[0])
        for row in connection.execute(
            "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    return (
        connection.execute("PRAGMA user_version").fetchone(),
        connection.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_schema "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
        ).fetchall(),
        {
            table: connection.execute(f'PRAGMA table_xinfo("{table}")').fetchall()
            for table in tables
        },
        {
            table: connection.execute(f'PRAGMA index_list("{table}")').fetchall()
            for table in tables
        },
        {
            table: connection.execute(
                f'SELECT * FROM "{table}" ORDER BY rowid'
            ).fetchall()
            for table in tables
        },
    )


def test_fresh_initialization_is_idempotent(tmp_path: Path) -> None:
    settings = _settings(tmp_path)

    assert initialize_database(settings) == SCHEMA_VERSION
    assert initialize_database(settings) == SCHEMA_VERSION

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert version == 2
        assert tables == {
            "experiments",
            "artifact_bundles",
            "execution_attempts",
            "artifact_files",
            "recovery_events",
        }


def test_connection_enables_foreign_keys(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000


def test_expected_indexes_and_foreign_key_declarations(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert {
            "idx_experiments_status_created",
            "idx_experiments_status_updated",
            "idx_artifact_bundles_state",
            "idx_execution_attempts_experiment_state",
            "idx_execution_attempts_owner",
            "idx_execution_attempts_process_filetime",
            "idx_artifact_files_bundle_path",
            "idx_recovery_events_experiment",
            "idx_recovery_events_attempt",
            "idx_recovery_events_bundle",
        } <= indexes

        artifact_foreign_keys = connection.execute(
            "PRAGMA foreign_key_list(artifact_bundles)"
        ).fetchall()
        attempt_foreign_keys = connection.execute(
            "PRAGMA foreign_key_list(execution_attempts)"
        ).fetchall()
        assert any(
            row[2] == "experiments" and row[6] == "RESTRICT"
            for row in artifact_foreign_keys
        )
        assert any(
            row[2] == "experiments" and row[6] == "RESTRICT"
            for row in attempt_foreign_keys
        )


def test_foreign_key_constraints_and_restrictive_deletion(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("BEGIN")
        experiment_id = "11111111-1111-4111-8111-111111111111"
        _insert_experiment(connection, experiment_id)
        attempt_id = "22222222-2222-4222-8222-222222222222"
        _insert_attempt(connection, attempt_id, experiment_id, 1)
        connection.execute(
            """
            INSERT INTO artifact_bundles (
                artifact_id, experiment_id, attempt_id, relative_path, bundle_state,
                created_at_ms
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                "33333333-3333-4333-8333-333333333333",
                experiment_id,
                attempt_id,
                "11111111-1111-4111-8111-111111111111/artifacts",
                "staging",
                1,
            ),
        )
        connection.execute("COMMIT")

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "DELETE FROM experiments WHERE experiment_id=?",
                ("11111111-1111-4111-8111-111111111111",),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO artifact_bundles (
                    artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    "44444444-4444-4444-8444-444444444444",
                    "missing-experiment",
                    "missing-attempt",
                    "missing/bundle",
                    "staging",
                    1,
                ),
            )


def test_check_unique_and_uuid_shape_constraints(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        _insert_experiment(connection)
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "44444444-4444-4444-8444-444444444444",
                    "invalid-state",
                    "base_grid",
                    "{}",
                    "1" * 64,
                    1,
                    1,
                    0,
                    1,
                ),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "11111111-1111-4111-8111-111111111111",
                    "queued",
                    "base_grid",
                    "{}",
                    "1" * 64,
                    1,
                    1,
                    0,
                    1,
                ),
            )


def test_invalid_configuration_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ApiSettings(database_path=tmp_path, artifact_root=tmp_path)
    with pytest.raises(ValueError):
        ApiSettings(database_path=tmp_path / "store.sqlite", sqlite_busy_timeout_ms=0)
    with pytest.raises(ValueError):
        ApiSettings(
            database_path=tmp_path / "store.sqlite", sqlite_busy_timeout_ms=60001
        )


def test_newer_database_version_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 3")

    with pytest.raises(MigrationError, match="newer"):
        initialize_database(settings)


def test_missing_migration_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0002_second.sql").write_text(
        "CREATE TABLE later(value INTEGER);", encoding="utf-8"
    )

    with pytest.raises(MigrationError, match="start at 1"):
        discover_migrations(directory)


def test_non_contiguous_migration_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_initial.sql").write_text(
        "CREATE TABLE first(value INTEGER);", encoding="utf-8"
    )
    (directory / "0003_third.sql").write_text(
        "CREATE TABLE third(value INTEGER);", encoding="utf-8"
    )

    with pytest.raises(MigrationError, match="contiguous"):
        discover_migrations(directory)


def test_migration_rollback_on_injected_failure(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_initial.sql").write_text(
        "CREATE TABLE rollback_probe(value INTEGER);\nINSERT INTO rollback_probe(value) VALUES (1);\nTHIS IS INVALID SQL;",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="failed"):
        initialize_database(settings, migrations_directory=directory)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        table = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='rollback_probe'"
        ).fetchone()
        assert table is None


def test_database_version_above_supported_schema_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)

    # Create a database whose version advertises migration 2 but whose schema is absent.
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 3")

    with pytest.raises(MigrationError, match="newer"):
        initialize_database(settings)


def test_sql_parser_preserves_strings_comments_and_triggers() -> None:
    sql = """
    CREATE TABLE parser_probe(value TEXT);
    INSERT INTO parser_probe(value) VALUES ('one;two');
    CREATE TABLE "quoted;identifier"(value TEXT);
    -- line comment; containing semicolon
    INSERT INTO parser_probe(value) VALUES ('line');
    /* block; comment */
    INSERT INTO parser_probe(value) VALUES ('block');
    CREATE TRIGGER parser_probe_trigger
    AFTER INSERT ON parser_probe
    BEGIN
        INSERT INTO parser_probe(value) VALUES ('trigger;one');
        INSERT INTO parser_probe(value) VALUES ('trigger;two');
    END;
    """

    statements = _split_sql_statements(sql)

    assert len(statements) == 6
    assert "one;two" in statements[1]
    assert "quoted;identifier" in statements[2]
    assert "line comment; containing semicolon" in "".join(statements)
    assert "block; comment" in "".join(statements)
    assert "CREATE TRIGGER" in statements[-1]
    assert "trigger;one" in statements[-1]
    assert "trigger;two" in statements[-1]


def test_sql_parser_accepts_terminated_trailing_block_comment() -> None:
    statements = _split_sql_statements(
        "CREATE TABLE complete(value INTEGER); /* trailing */"
    )
    assert len(statements) == 1


def test_check_extraction_ignores_comments_but_preserves_quoted_content() -> None:
    sql = """CREATE TABLE probe (
        value TEXT CHECK ((length(value) > 0) AND value != 'CHECK (fake)'
                          AND value != "CHECK" AND value != `CHECK` AND value != [CHECK])
    ); -- CHECK (line_comment)
    /* CHECK (block_comment) */"""

    checks = _extract_check_expressions(sql)

    assert len(checks) == 1
    expression = next(iter(checks))
    assert "length(value) > 0" in expression
    assert "'CHECK (fake)'" in expression
    assert '"CHECK"' in expression
    assert "`CHECK`" in expression
    assert "[CHECK]" in expression
    assert "line_comment" not in expression
    assert "block_comment" not in expression


def test_sql_parser_accepts_trailing_line_comment() -> None:
    statements = _split_sql_statements(
        "CREATE TABLE complete(value INTEGER); -- trailing"
    )
    assert len(statements) == 1


def test_sql_parser_rejects_unterminated_trailing_block_comment() -> None:
    with pytest.raises(MigrationError, match="unterminated trailing block comment"):
        _split_sql_statements("CREATE TABLE complete(value INTEGER); /* unfinished")


def test_sql_parser_rejects_statement_then_unterminated_comment() -> None:
    with pytest.raises(MigrationError, match="unterminated trailing block comment"):
        _split_sql_statements(
            "CREATE TABLE complete(value INTEGER);\nSELECT 1; /* unfinished"
        )


def test_malformed_trailing_comment_rolls_back_migration(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    directory = tmp_path / "migrations"
    directory.mkdir()
    (directory / "0001_initial.sql").write_text(
        "CREATE TABLE rollback_comment(value INTEGER); /* unfinished",
        encoding="utf-8",
    )

    with pytest.raises(MigrationError, match="unterminated trailing block comment"):
        initialize_database(settings, migrations_directory=directory)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name='rollback_comment'"
            ).fetchone()
            is None
        )


def test_sql_parser_rejects_incomplete_trailing_statement() -> None:
    with pytest.raises(MigrationError, match="incomplete trailing"):
        _split_sql_statements(
            "CREATE TABLE complete(value INTEGER);\nCREATE TABLE incomplete"
        )


def test_sql_parser_handles_double_quoted_identifier() -> None:
    statements = _split_sql_statements('CREATE TABLE "double;quoted"(value INTEGER);')
    assert len(statements) == 1
    assert "double;quoted" in statements[0]


def test_incompatible_user_version_zero_with_unexpected_table_is_rejected(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("CREATE TABLE unexpected(value INTEGER)")

    with pytest.raises(MigrationError, match="unexpected schema"):
        initialize_database(settings)

    with connection_factory(settings) as connection:
        names = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table'"
            )
        }
        assert "unexpected" in names
        assert "experiments" not in names


def test_version_one_missing_required_table_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")

    with pytest.raises(MigrationError, match="missing required tables"):
        initialize_database(settings)


def test_conflicting_schema_object_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute("CREATE TABLE experiments(value INTEGER)")

    with pytest.raises(MigrationError, match="missing required tables"):
        initialize_database(settings)


def test_relative_absolute_aliases_and_dotdot_aliases_are_rejected(
    tmp_path: Path,
) -> None:
    database = tmp_path / "data" / "fairtriage.sqlite3"
    settings = ApiSettings(
        database_path=database,
        artifact_root=database.relative_to(tmp_path).parent,
    )
    assert settings.database_path == database.resolve(strict=False)

    with pytest.raises(ValueError, match="database file must not be inside"):
        ApiSettings(
            database_path=database, artifact_root=tmp_path / "data" / ".." / "data"
        )


def test_database_inside_artifact_root_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="database file must not be inside"):
        ApiSettings(
            database_path=tmp_path / "artifacts" / "fairtriage.sqlite3",
            artifact_root=tmp_path / "artifacts",
        )


def test_artifact_root_inside_database_path_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="artifact root must not be inside"):
        ApiSettings(
            database_path=tmp_path / "data.sqlite3",
            artifact_root=tmp_path / "data.sqlite3" / "artifacts",
        )


def test_existing_directory_database_path_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path / "database.sqlite3"
    directory.mkdir()
    settings = ApiSettings(
        database_path=directory, artifact_root=tmp_path / "artifacts"
    )

    with pytest.raises(Exception, match="regular file"):
        initialize_database(settings)


def test_run_count_and_progress_constraints(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        for run_count, run_index in [(0, 0), (1, 2)]:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    """
                    INSERT INTO experiments (
                        experiment_id, status, workflow, manifest_json, manifest_sha256,
                        created_at_ms, updated_at_ms, run_index, run_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        f"{run_count}{run_index}".rjust(36, "a"),
                        "queued",
                        "base_grid",
                        "{}",
                        "0" * 64,
                        1,
                        1,
                        run_index,
                        run_count,
                    ),
                )


def test_canonical_uuid_v4_constraints(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """
                INSERT INTO experiments (
                    experiment_id, status, workflow, manifest_json, manifest_sha256,
                    created_at_ms, updated_at_ms, run_index, run_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "AAAAAAAA-AAAA-4AAA-8AAA-AAAAAAAAAAAA",
                    "queued",
                    "base_grid",
                    "{}",
                    "0" * 64,
                    1,
                    1,
                    0,
                    1,
                ),
            )


def test_symlink_alias_case_when_supported(tmp_path: Path) -> None:
    target = tmp_path / "artifacts"
    target.mkdir()
    alias = tmp_path / "artifact-alias"

    try:
        alias.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("directory symlinks are not supported in this environment")

    with pytest.raises(ValueError, match="database file must not be inside"):
        ApiSettings(
            database_path=alias / "fairtriage.sqlite3",
            artifact_root=target,
        )


def test_sequential_initialization_is_idempotent_after_migration(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    assert initialize_database(settings) == SCHEMA_VERSION

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (2,)
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        assert tables == {
            "experiments",
            "artifact_bundles",
            "execution_attempts",
            "artifact_files",
            "recovery_events",
        }

    assert initialize_database(settings) == SCHEMA_VERSION


def test_version_one_missing_column_is_rejected_without_mutation(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute("CREATE TABLE experiments(experiment_id TEXT PRIMARY KEY)")
        connection.execute(
            "CREATE TABLE artifact_bundles(artifact_id TEXT PRIMARY KEY)"
        )
        connection.execute(
            "CREATE TABLE execution_attempts(attempt_id TEXT PRIMARY KEY)"
        )

    with pytest.raises(MigrationError, match="missing column"):
        initialize_database(settings)

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (1,)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name='experiments'"
            ).fetchone()
            is not None
        )


def test_version_one_wrong_type_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute(
            "CREATE TABLE experiments(experiment_id TEXT PRIMARY KEY, status TEXT, workflow TEXT, manifest_json TEXT, manifest_sha256 TEXT, created_at_ms TEXT, updated_at_ms INTEGER, started_at_ms INTEGER, finished_at_ms INTEGER, cancel_requested_at_ms INTEGER, timed_out_at_ms INTEGER, interrupted_at_ms INTEGER, run_index INTEGER NOT NULL, run_count INTEGER NOT NULL, safe_error_code TEXT, safe_error_summary TEXT, recovery_reason_code TEXT)"
        )
        connection.execute(
            "CREATE TABLE artifact_bundles(artifact_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL UNIQUE, relative_path TEXT NOT NULL, bundle_state TEXT NOT NULL, bundle_manifest_sha256 TEXT, created_at_ms INTEGER NOT NULL, published_at_ms INTEGER)"
        )
        connection.execute(
            "CREATE TABLE execution_attempts(attempt_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL, attempt_number INTEGER NOT NULL, owner_instance_id TEXT NOT NULL, process_id INTEGER, process_started_at_ms INTEGER, attempt_state TEXT NOT NULL, claimed_at_ms INTEGER, heartbeat_at_ms INTEGER, ended_at_ms INTEGER)"
        )

    with pytest.raises(MigrationError, match="has type|compatible"):
        initialize_database(settings)


def test_version_two_missing_required_index_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("DROP INDEX idx_experiments_status_created")

    with pytest.raises(MigrationError, match="index|missing"):
        initialize_database(settings)


@pytest.mark.parametrize(
    "table_name,index_name,create_sql",
    [
        (
            "experiments",
            "idx_experiments_status_created",
            "CREATE INDEX idx_experiments_status_created "
            "ON experiments(status, created_at_ms, experiment_id) WHERE status='queued'",
        ),
        (
            "artifact_bundles",
            "idx_artifact_bundles_experiment_artifact",
            "CREATE UNIQUE INDEX idx_artifact_bundles_experiment_artifact "
            "ON artifact_bundles(experiment_id, artifact_id) WHERE artifact_id IS NOT NULL",
        ),
    ],
)
def test_version_two_partial_index_cannot_satisfy_required_index(
    tmp_path: Path, table_name: str, index_name: str, create_sql: str
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    with connection_factory(settings) as connection:
        connection.execute(f'DROP INDEX "{index_name}"')
        connection.execute(create_sql)
        indexes = connection.execute(f'PRAGMA index_list("{table_name}")').fetchall()
        expected = next(row for row in indexes if row[1] == index_name)
        assert expected[4] == 1

    with pytest.raises(MigrationError, match="incompatible index"):
        initialize_database(settings)


def test_partial_unique_index_does_not_satisfy_unique_key_contract() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE unique_probe(left_key TEXT, right_key TEXT)")
        connection.execute(
            "CREATE UNIQUE INDEX partial_unique_probe "
            "ON unique_probe(left_key, right_key) WHERE left_key IS NOT NULL"
        )
        assert not _has_unique_index(
            connection, "unique_probe", ("left_key", "right_key")
        )
    finally:
        connection.close()


def test_v1_missing_required_index_is_rejected_before_upgrade(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    connection.execute("DROP INDEX idx_execution_attempts_owner")
    connection.close()

    with pytest.raises(MigrationError, match="index|missing"):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert unchanged.execute("PRAGMA user_version").fetchone() == (1,)
        assert unchanged.execute(
            "SELECT name FROM sqlite_schema WHERE name='execution_attempts'"
        ).fetchone() == ("execution_attempts",)
        assert (
            unchanged.execute(
                "SELECT name FROM sqlite_schema WHERE name='execution_attempts_v2'"
            ).fetchone()
            is None
        )


def test_version_one_wrong_foreign_key_action_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute(
            "CREATE TABLE experiments(experiment_id TEXT PRIMARY KEY, status TEXT NOT NULL, workflow TEXT NOT NULL, manifest_json TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL, started_at_ms INTEGER, finished_at_ms INTEGER, cancel_requested_at_ms INTEGER, timed_out_at_ms INTEGER, interrupted_at_ms INTEGER, run_index INTEGER NOT NULL, run_count INTEGER NOT NULL, safe_error_code TEXT, safe_error_summary TEXT, recovery_reason_code TEXT)"
        )
        connection.execute(
            "CREATE TABLE artifact_bundles(artifact_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL UNIQUE REFERENCES experiments(experiment_id) ON DELETE CASCADE, relative_path TEXT NOT NULL, bundle_state TEXT NOT NULL, bundle_manifest_sha256 TEXT, created_at_ms INTEGER NOT NULL, published_at_ms INTEGER)"
        )
        connection.execute(
            "CREATE TABLE execution_attempts(attempt_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id) ON DELETE CASCADE, attempt_number INTEGER NOT NULL, owner_instance_id TEXT NOT NULL, process_id INTEGER, process_started_at_ms INTEGER, attempt_state TEXT NOT NULL, claimed_at_ms INTEGER, heartbeat_at_ms INTEGER, ended_at_ms INTEGER, UNIQUE (experiment_id, attempt_number))"
        )
        connection.execute(
            "CREATE INDEX idx_experiments_status_created ON experiments(status, created_at_ms, experiment_id)"
        )
        connection.execute(
            "CREATE INDEX idx_experiments_status_updated ON experiments(status, updated_at_ms)"
        )
        connection.execute(
            "CREATE INDEX idx_artifact_bundles_state ON artifact_bundles(bundle_state, created_at_ms)"
        )
        connection.execute(
            "CREATE INDEX idx_execution_attempts_experiment_state ON execution_attempts(experiment_id, attempt_state)"
        )
        connection.execute(
            "CREATE INDEX idx_execution_attempts_owner ON execution_attempts(owner_instance_id, attempt_state)"
        )

    with pytest.raises(MigrationError, match="foreign[- ]key"):
        initialize_database(settings)


def test_version_one_missing_or_altered_check_is_rejected(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        connection.execute("PRAGMA user_version = 1")
        connection.execute(
            "CREATE TABLE experiments(experiment_id TEXT PRIMARY KEY, status TEXT NOT NULL, workflow TEXT NOT NULL, manifest_json TEXT NOT NULL, manifest_sha256 TEXT NOT NULL, created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL, started_at_ms INTEGER, finished_at_ms INTEGER, cancel_requested_at_ms INTEGER, timed_out_at_ms INTEGER, interrupted_at_ms INTEGER, run_index INTEGER NOT NULL, run_count INTEGER NOT NULL, safe_error_code TEXT, safe_error_summary TEXT, recovery_reason_code TEXT)"
        )
        connection.execute(
            "CREATE TABLE artifact_bundles(artifact_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL UNIQUE REFERENCES experiments(experiment_id) ON DELETE RESTRICT, relative_path TEXT NOT NULL, bundle_state TEXT NOT NULL CHECK (bundle_state IN ('staging', 'published', 'incomplete')), bundle_manifest_sha256 TEXT, created_at_ms INTEGER NOT NULL, published_at_ms INTEGER)"
        )
        connection.execute(
            "CREATE TABLE execution_attempts(attempt_id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(experiment_id) ON DELETE RESTRICT, attempt_number INTEGER NOT NULL, owner_instance_id TEXT NOT NULL, process_id INTEGER, process_started_at_ms INTEGER, attempt_state TEXT NOT NULL CHECK (attempt_state IN ('claimed', 'running', 'stopped', 'unknown')), claimed_at_ms INTEGER, heartbeat_at_ms INTEGER, ended_at_ms INTEGER, UNIQUE (experiment_id, attempt_number))"
        )
        connection.execute(
            "CREATE INDEX idx_experiments_status_created ON experiments(status, created_at_ms, experiment_id)"
        )
        connection.execute(
            "CREATE INDEX idx_experiments_status_updated ON experiments(status, updated_at_ms)"
        )
        connection.execute(
            "CREATE INDEX idx_artifact_bundles_state ON artifact_bundles(bundle_state, created_at_ms)"
        )
        connection.execute(
            "CREATE INDEX idx_execution_attempts_experiment_state ON execution_attempts(experiment_id, attempt_state)"
        )
        connection.execute(
            "CREATE INDEX idx_execution_attempts_owner ON execution_attempts(owner_instance_id, attempt_state)"
        )

    with pytest.raises(MigrationError, match="missing column|state/workflow|progress"):
        initialize_database(settings)


def test_v2_migration_preserves_populated_v1_rows(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_ids = [
        "11111111-1111-4111-8111-111111111111",
        "22222222-2222-4222-8222-222222222222",
        "33333333-3333-4333-8333-333333333333",
    ]
    for experiment_id in experiment_ids:
        _insert_experiment(connection, experiment_id)

    legacy_attempts = [
        (
            "44444444-4444-4444-8444-444444444444",
            experiment_ids[0],
            1,
            "owner-a",
            None,
            123,
            "running",
            1,
            2,
            None,
        ),
        (
            "55555555-5555-4555-8555-555555555555",
            experiment_ids[0],
            2,
            "owner-a",
            222,
            223,
            "stopped",
            3,
            4,
            5,
        ),
        (
            "66666666-6666-4666-8666-666666666666",
            experiment_ids[1],
            1,
            "owner-b",
            4294967296,
            None,
            "claimed",
            6,
            None,
            None,
        ),
    ]
    connection.executemany(
        """
        INSERT INTO execution_attempts (
            attempt_id, experiment_id, attempt_number, owner_instance_id, process_id,
            process_started_at_ms, attempt_state, claimed_at_ms, heartbeat_at_ms, ended_at_ms
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        legacy_attempts,
    )
    legacy_bundles = [
        (
            "77777777-7777-4777-8777-777777777777",
            experiment_ids[0],
            "legacy/staging",
            "staging",
            None,
            7,
            None,
        ),
        (
            "88888888-8888-4888-8888-888888888888",
            experiment_ids[1],
            "legacy/published",
            "published",
            "a" * 64,
            8,
            None,
        ),
        (
            "99999999-9999-4999-8999-999999999999",
            experiment_ids[2],
            "legacy/incomplete",
            "incomplete",
            None,
            9,
            10,
        ),
    ]
    connection.executemany(
        """
        INSERT INTO artifact_bundles (
            artifact_id, experiment_id, relative_path, bundle_state,
            bundle_manifest_sha256, created_at_ms, published_at_ms
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        legacy_bundles,
    )
    expected_experiments = connection.execute(
        "SELECT experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count FROM experiments ORDER BY experiment_id"
    ).fetchall()
    expected_attempts = connection.execute(
        "SELECT attempt_id, experiment_id, attempt_number, owner_instance_id, process_id, process_started_at_ms, attempt_state, claimed_at_ms, heartbeat_at_ms, ended_at_ms FROM execution_attempts ORDER BY attempt_id"
    ).fetchall()
    expected_bundles = connection.execute(
        "SELECT artifact_id, experiment_id, relative_path, bundle_state, bundle_manifest_sha256, created_at_ms, published_at_ms FROM artifact_bundles ORDER BY artifact_id"
    ).fetchall()
    connection.close()

    assert initialize_database(settings) == 2

    with connection_factory(settings) as migrated:
        assert migrated.execute("PRAGMA user_version").fetchone() == (2,)
        assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
        assert (
            migrated.execute(
                "SELECT experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count FROM experiments ORDER BY experiment_id"
            ).fetchall()
            == expected_experiments
        )
        assert (
            migrated.execute(
                "SELECT attempt_id, experiment_id, attempt_number, owner_instance_id, process_id, process_started_at_ms, attempt_state, claimed_at_ms, heartbeat_at_ms, ended_at_ms FROM execution_attempts ORDER BY attempt_id"
            ).fetchall()
            == expected_attempts
        )
        assert (
            migrated.execute(
                "SELECT artifact_id, experiment_id, relative_path, bundle_state, bundle_manifest_sha256, created_at_ms, published_at_ms FROM artifact_bundles ORDER BY artifact_id"
            ).fetchall()
            == expected_bundles
        )
        assert migrated.execute(
            "SELECT attempt_id, process_creation_filetime, process_creation_observed_at_ms, creation_outcome, launch_failure_code, launch_failure_evidence_ref, wait_outcome, exit_code, direct_exit_observed_at_ms, job_assignment_state, job_assignment_observed_at_ms, job_active_process_count, job_active_process_observed_at_ms, cancel_requested_at_ms, cancel_delivery_state, cancel_delivery_observed_at_ms, handle_cleanup_state, handle_cleanup_observed_at_ms, updated_at_ms FROM execution_attempts ORDER BY attempt_id"
        ).fetchall() == [(row[0],) + (None,) * 18 for row in expected_attempts]
        assert migrated.execute(
            "SELECT attempt_id FROM artifact_bundles ORDER BY artifact_id"
        ).fetchall() == [(None,)] * len(legacy_bundles)
        assert migrated.execute(
            "SELECT bundle_state, published_at_ms FROM artifact_bundles WHERE artifact_id=?",
            (legacy_bundles[1][0],),
        ).fetchone() == ("published", None)


def test_v2_attempt_states_filetime_and_exit_evidence(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    migration_dir = (
        Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    )

    assert initialize_database(settings, migrations_directory=migration_dir) == 2

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        experiment_id = "11111111-1111-4111-8111-111111111111"
        connection.execute(
            "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, 'queued', 'base_grid', '{}', ?, 1, 1, 0, 1)",
            (experiment_id, "0" * 64),
        )

        attempt_ids = [
            "22222222-2222-4222-8222-222222222222",
            "33333333-3333-4233-8333-333333333333",
        ]
        connection.execute(
            "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms, claimed_at_ms, updated_at_ms) VALUES (?, ?, 1, 'owner', 'running', 'created', 1234, '0123456789ABCDEF', 1, 1, 1)",
            (attempt_ids[0], experiment_id),
        )
        connection.execute(
            "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms, wait_outcome, exit_code, direct_exit_observed_at_ms, claimed_at_ms, updated_at_ms) VALUES (?, ?, 2, 'owner', 'stopped', 'created', 1235, 'FEDCBA9876543210', 1, 'exited', 0, 2, 1, 2)",
            (attempt_ids[1], experiment_id),
        )

        assert connection.execute(
            "SELECT process_creation_filetime FROM execution_attempts WHERE attempt_id=?",
            (attempt_ids[0],),
        ).fetchone() == ("0123456789ABCDEF",)
        connection.execute(
            "UPDATE execution_attempts SET job_assignment_state='assigned', job_assignment_observed_at_ms=3, job_active_process_count=0, job_active_process_observed_at_ms=3, cancel_requested_at_ms=4, cancel_delivery_state='delivered', cancel_delivery_observed_at_ms=5, handle_cleanup_state='succeeded', handle_cleanup_observed_at_ms=6 WHERE attempt_id=?",
            (attempt_ids[0],),
        )
        assert connection.execute(
            "SELECT job_assignment_state, job_assignment_observed_at_ms, job_active_process_count, job_active_process_observed_at_ms, cancel_requested_at_ms, cancel_delivery_state, cancel_delivery_observed_at_ms, handle_cleanup_state, handle_cleanup_observed_at_ms FROM execution_attempts WHERE attempt_id=?",
            (attempt_ids[0],),
        ).fetchone() == ("assigned", 3, 0, 3, 4, "delivered", 5, "succeeded", 6)

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, claimed_at_ms, updated_at_ms) VALUES (?, ?, 3, 'owner', 'unsupported', 'not_attempted', 1, 1)",
                ("44444444-4444-4244-8444-444444444444", experiment_id),
            )

        for attempt_number, malformed_filetime in enumerate(
            ("NOT-HEX", "0123456789ABCDE", "0123456789abcdef"), 4
        ):
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms, claimed_at_ms, updated_at_ms) VALUES (?, ?, ?, 'owner', 'running', 'created', 1236, ?, 1, 1, 1)",
                    (
                        f"55555555-5555-4555-8555-{attempt_number:012d}",
                        experiment_id,
                        attempt_number,
                        malformed_filetime,
                    ),
                )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, launch_failure_code, claimed_at_ms, updated_at_ms) VALUES (?, ?, 5, 'owner', 'launch_failed', 'launch_failed', NULL, NULL, 'create-process-failed', 1, 1)",
                ("66666666-6666-4666-8666-666666666666", experiment_id),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, process_creation_observed_at_ms, launch_failure_code, launch_failure_evidence_ref) VALUES (?, ?, 7, 'owner', 'launch_failed', 2, 'create-process-failed', 'evidence:call-result-7')",
                ("88888888-8888-4888-8888-888888888888", experiment_id),
            )

        connection.execute(
            "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_creation_observed_at_ms, launch_failure_code, launch_failure_evidence_ref, claimed_at_ms, updated_at_ms) VALUES (?, ?, 6, 'owner', 'launch_failed', 'proven_no_child', 2, 'create-process-failed', 'evidence:call-result-6', 1, 2)",
            ("77777777-7777-4777-8777-777777777777", experiment_id),
        )


def test_v2_attempt_numeric_storage_classes_rejected_on_insert_and_update(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    numeric_fields = (
        "attempt_number",
        "process_id",
        "process_started_at_ms",
        "claimed_at_ms",
        "heartbeat_at_ms",
        "ended_at_ms",
    )

    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        insert_columns = (
            "attempt_id",
            "experiment_id",
            "attempt_number",
            "owner_instance_id",
            "attempt_state",
            "process_id",
            "process_started_at_ms",
            "claimed_at_ms",
            "heartbeat_at_ms",
            "ended_at_ms",
        )
        insert_sql = (
            f"INSERT INTO execution_attempts ({', '.join(insert_columns)}) "
            f"VALUES ({', '.join(':' + column for column in insert_columns)})"
        )
        invalid_values = tuple(
            (field, bad_value)
            for field in numeric_fields
            for bad_value in (1.5, sqlite3.Binary(b"7"))
        )
        for number, (field, bad_value) in enumerate(invalid_values, 10):
            values = {
                "attempt_id": f"cccccccc-cccc-4ccc-8ccc-{number:012d}",
                "experiment_id": experiment_id,
                "attempt_number": number,
                "owner_instance_id": "owner",
                "attempt_state": "unknown",
                "process_id": None,
                "process_started_at_ms": None,
                "claimed_at_ms": None,
                "heartbeat_at_ms": None,
                "ended_at_ms": None,
            }
            values[field] = bad_value
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(insert_sql, values)

        valid_attempt = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        connection.execute(
            "INSERT INTO execution_attempts "
            "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
            "process_id, process_started_at_ms, claimed_at_ms, heartbeat_at_ms, ended_at_ms) "
            "VALUES (?, ?, 1, 'owner', 'unknown', 2, 3, 4, 5, 6)",
            (valid_attempt, experiment_id),
        )
        assert (
            connection.execute(
                "SELECT typeof(attempt_number), typeof(process_id), "
                "typeof(process_started_at_ms), typeof(claimed_at_ms), "
                "typeof(heartbeat_at_ms), typeof(ended_at_ms) "
                "FROM execution_attempts WHERE attempt_id=?",
                (valid_attempt,),
            ).fetchone()
            == ("integer",) * 6
        )

        for field, bad_value in invalid_values:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(
                    f'UPDATE execution_attempts SET "{field}"=? WHERE attempt_id=?',
                    (bad_value, valid_attempt),
                )
            stored = connection.execute(
                f'SELECT typeof("{field}"), "{field}" FROM execution_attempts WHERE attempt_id=?',
                (valid_attempt,),
            ).fetchone()
            assert stored == ("integer", numeric_fields.index(field) + 1)

        null_attempt = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        _insert_attempt(connection, null_attempt, experiment_id, 2, "unknown")
        assert (
            connection.execute(
                "SELECT process_id, process_started_at_ms, claimed_at_ms, heartbeat_at_ms, ended_at_ms "
                "FROM execution_attempts WHERE attempt_id=?",
                (null_attempt,),
            ).fetchone()
            == (None,) * 5
        )


def test_v2_legacy_attempt_numeric_storage_classes_are_preserved(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    attempt_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    legacy_values = (
        sqlite3.Binary(b"legacy-pid"),
        1.5,
        sqlite3.Binary(b"legacy-claimed"),
        2.5,
        sqlite3.Binary(b"legacy-ended"),
    )
    _insert_experiment(connection, experiment_id)
    connection.execute(
        "INSERT INTO execution_attempts "
        "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
        "process_id, process_started_at_ms, claimed_at_ms, heartbeat_at_ms, ended_at_ms) "
        "VALUES (?, ?, 1, 'legacy-owner', 'claimed', ?, ?, ?, ?, ?)",
        (attempt_id, experiment_id, *legacy_values),
    )
    fields = (
        "process_id, process_started_at_ms, claimed_at_ms, heartbeat_at_ms, ended_at_ms"
    )
    before = connection.execute(
        f"SELECT {', '.join(f'typeof({field})' for field in fields.split(', '))}, {fields} "
        "FROM execution_attempts WHERE attempt_id=?",
        (attempt_id,),
    ).fetchone()
    connection.close()

    assert initialize_database(settings) == 2
    with connection_factory(settings) as migrated:
        after = migrated.execute(
            f"SELECT {', '.join(f'typeof({field})' for field in fields.split(', '))}, {fields} "
            "FROM execution_attempts WHERE attempt_id=?",
            (attempt_id,),
        ).fetchone()
        assert after == before
        migrated.execute(
            "UPDATE execution_attempts SET owner_instance_id='legacy-owner-updated' "
            "WHERE attempt_id=?",
            (attempt_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE execution_attempts SET process_started_at_ms=3.5 WHERE attempt_id=?",
                (attempt_id,),
            )


def test_lifecycle_evidence_updates_reject_legacy_noncanonical_numeric_values(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    blob_process_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    real_process_time = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    blob_heartbeat = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    _insert_experiment(connection, experiment_id)
    connection.executemany(
        "INSERT INTO execution_attempts "
        "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
        "process_id, process_started_at_ms, claimed_at_ms, heartbeat_at_ms, ended_at_ms) "
        "VALUES (?, ?, ?, 'legacy-owner', 'claimed', ?, ?, ?, ?, ?)",
        [
            (
                blob_process_id,
                experiment_id,
                1,
                sqlite3.Binary(b"legacy-pid"),
                4,
                5,
                6,
                7,
            ),
            (real_process_time, experiment_id, 2, 123, 1.5, 5, 6, 7),
            (
                blob_heartbeat,
                experiment_id,
                3,
                123,
                4,
                5,
                sqlite3.Binary(b"legacy-heartbeat"),
                7,
            ),
        ],
    )
    connection.close()

    assert initialize_database(settings) == 2
    with connection_factory(settings) as migrated:

        def stored_attempt(attempt_id: str) -> tuple:
            return (
                migrated.execute(
                    "SELECT * FROM execution_attempts WHERE attempt_id=?", (attempt_id,)
                ).fetchone(),
                migrated.execute(
                    "SELECT typeof(attempt_number), typeof(process_id), "
                    "typeof(process_started_at_ms), typeof(claimed_at_ms), "
                    "typeof(heartbeat_at_ms), typeof(ended_at_ms) "
                    "FROM execution_attempts WHERE attempt_id=?",
                    (attempt_id,),
                ).fetchone(),
            )

        blob_pid_before = stored_attempt(blob_process_id)
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE execution_attempts SET attempt_state='running', "
                "creation_outcome='created', process_creation_filetime='0123456789ABCDEF', "
                "process_creation_observed_at_ms=10 WHERE attempt_id=?",
                (blob_process_id,),
            )
        assert stored_attempt(blob_process_id) == blob_pid_before

        real_time_before = stored_attempt(real_process_time)
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE execution_attempts SET attempt_state='running', "
                "creation_outcome='created', process_creation_filetime='0123456789ABCDEF', "
                "process_creation_observed_at_ms=10 WHERE attempt_id=?",
                (real_process_time,),
            )
        assert stored_attempt(real_process_time) == real_time_before

        blob_heartbeat_before = stored_attempt(blob_heartbeat)
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE execution_attempts SET attempt_state='stopped', "
                "creation_outcome='created', process_creation_filetime='0123456789ABCDEF', "
                "process_creation_observed_at_ms=10, wait_outcome='exited', exit_code=0, "
                "direct_exit_observed_at_ms=11 WHERE attempt_id=?",
                (blob_heartbeat,),
            )
        assert stored_attempt(blob_heartbeat) == blob_heartbeat_before

        migrated.execute(
            "UPDATE execution_attempts SET owner_instance_id='legacy-owner-reviewed' "
            "WHERE attempt_id=?",
            (blob_heartbeat,),
        )
        assert migrated.execute(
            "SELECT attempt_state, typeof(heartbeat_at_ms), heartbeat_at_ms "
            "FROM execution_attempts WHERE attempt_id=?",
            (blob_heartbeat,),
        ).fetchone() == ("claimed", "blob", b"legacy-heartbeat")

        migrated.execute(
            "UPDATE execution_attempts SET process_id=456, attempt_state='running', "
            "creation_outcome='created', process_creation_filetime='0123456789ABCDEF', "
            "process_creation_observed_at_ms=10 WHERE attempt_id=?",
            (blob_process_id,),
        )
        assert migrated.execute(
            "SELECT typeof(process_id), process_id, attempt_state "
            "FROM execution_attempts WHERE attempt_id=?",
            (blob_process_id,),
        ).fetchone() == ("integer", 456, "running")


@pytest.mark.parametrize(
    "bad_attempt_number", [1.5, pytest.param(sqlite3.Binary(b"1"), id="blob")]
)
def test_v1_noninteger_attempt_number_rejected_without_rewrite(
    tmp_path: Path, bad_attempt_number: object
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    _insert_experiment(connection, experiment_id)
    connection.execute(
        "INSERT INTO execution_attempts "
        "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state) "
        "VALUES ('bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb', ?, ?, 'owner', 'claimed')",
        (experiment_id, bad_attempt_number),
    )
    before = _v1_state_snapshot(connection)
    connection.close()

    with pytest.raises(MigrationError, match="noncanonical attempt_number"):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert _v1_state_snapshot(unchanged) == before


def test_v2_cancellation_and_cleanup_observations_require_consistent_timestamps(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        base_attempt = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        _insert_attempt(connection, base_attempt, experiment_id, 1, "unknown")

        for number, columns, values in (
            (
                2,
                "cancel_delivery_state",
                "'delivered'",
            ),
            (
                3,
                "cancel_requested_at_ms, cancel_delivery_state",
                "1, 'delivered'",
            ),
            (
                4,
                "handle_cleanup_state",
                "'succeeded'",
            ),
        ):
            attempt_id = f"cccccccc-cccc-4ccc-8ccc-{number:012d}"
            statement = (
                "INSERT INTO execution_attempts "
                "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
                f"{columns}) VALUES (?, ?, {number}, 'owner', 'unknown', {values})"
            )
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, (attempt_id, experiment_id))

        valid_cancel = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        _insert_attempt(connection, valid_cancel, experiment_id, 5, "unknown")
        connection.execute(
            "UPDATE execution_attempts SET cancel_requested_at_ms=10, "
            "cancel_delivery_state='delivered', cancel_delivery_observed_at_ms=11 "
            "WHERE attempt_id=?",
            (valid_cancel,),
        )
        connection.execute(
            "UPDATE execution_attempts SET handle_cleanup_state='succeeded', "
            "handle_cleanup_observed_at_ms=12 WHERE attempt_id=?",
            (valid_cancel,),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE execution_attempts SET cancel_delivery_state='delivered' "
                "WHERE attempt_id=?",
                (base_attempt,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE execution_attempts SET cancel_requested_at_ms=13, "
                "cancel_delivery_state='delivered' WHERE attempt_id=?",
                (base_attempt,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE execution_attempts SET handle_cleanup_state='succeeded' "
                "WHERE attempt_id=?",
                (base_attempt,),
            )


def test_attempt_owned_published_bundles_require_publication_timestamp(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    attempt_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        _insert_attempt(connection, attempt_id, experiment_id, 1)

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_bundles "
                "(artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) "
                "VALUES ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', ?, ?, 'published/no-time', 'published', 1)",
                (experiment_id, attempt_id),
            )

        connection.execute(
            "INSERT INTO artifact_bundles "
            "(artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms, published_at_ms) "
            "VALUES ('dddddddd-dddd-4ddd-8ddd-dddddddddddd', ?, ?, 'valid/published', 'published', 1, 2)",
            (experiment_id, attempt_id),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE artifact_bundles SET published_at_ms=2.5 "
                "WHERE artifact_id='dddddddd-dddd-4ddd-8ddd-dddddddddddd'"
            )
        staging_id = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        staging_attempt = "ffffffff-ffff-4fff-8fff-ffffffffffff"
        _insert_attempt(connection, staging_attempt, experiment_id, 2)
        connection.execute(
            "INSERT INTO artifact_bundles "
            "(artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) "
            "VALUES (?, ?, ?, 'staging/update', 'staging', 1)",
            (staging_id, experiment_id, staging_attempt),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE artifact_bundles SET bundle_state='published' WHERE artifact_id=?",
                (staging_id,),
            )
        connection.execute(
            "UPDATE artifact_bundles SET bundle_state='published', published_at_ms=2 "
            "WHERE artifact_id=?",
            (staging_id,),
        )


def test_legacy_publication_timestamp_exception_is_transition_bounded(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    published_experiment = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    staging_experiment = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    _insert_experiment(connection, published_experiment)
    _insert_experiment(connection, staging_experiment)
    legacy_published_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    legacy_staging_id = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    connection.execute(
        "INSERT INTO artifact_bundles "
        "(artifact_id, experiment_id, relative_path, bundle_state, created_at_ms, published_at_ms) "
        "VALUES (?, ?, 'legacy/published', 'published', 1, NULL)",
        (legacy_published_id, published_experiment),
    )
    connection.execute(
        "INSERT INTO artifact_bundles "
        "(artifact_id, experiment_id, relative_path, bundle_state, created_at_ms, published_at_ms) "
        "VALUES (?, ?, 'legacy/staging', 'staging', 2, NULL)",
        (legacy_staging_id, staging_experiment),
    )
    before = connection.execute(
        "SELECT artifact_id, experiment_id, relative_path, bundle_state, "
        "bundle_manifest_sha256, created_at_ms, published_at_ms "
        "FROM artifact_bundles ORDER BY artifact_id"
    ).fetchall()
    connection.close()

    assert initialize_database(settings) == 2
    with connection_factory(settings) as migrated:
        assert migrated.execute(
            "SELECT artifact_id, experiment_id, attempt_id, relative_path, bundle_state, "
            "bundle_manifest_sha256, created_at_ms, published_at_ms "
            "FROM artifact_bundles ORDER BY artifact_id"
        ).fetchall() == [
            (row[0], row[1], None, row[2], row[3], row[4], row[5], row[6])
            for row in before
        ]

        migrated.execute(
            "UPDATE artifact_bundles SET bundle_state='published' WHERE artifact_id=?",
            (legacy_published_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE artifact_bundles SET bundle_state='published' "
                "WHERE artifact_id=?",
                (legacy_staging_id,),
            )
        migrated.execute(
            "UPDATE artifact_bundles SET bundle_state='published', published_at_ms=20 "
            "WHERE artifact_id=?",
            (legacy_staging_id,),
        )

        migrated.execute(
            "UPDATE artifact_bundles SET bundle_state='staging' WHERE artifact_id=?",
            (legacy_published_id,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            migrated.execute(
                "UPDATE artifact_bundles SET bundle_state='published' "
                "WHERE artifact_id=?",
                (legacy_published_id,),
            )
        migrated.execute(
            "UPDATE artifact_bundles SET bundle_state='published', published_at_ms=30 "
            "WHERE artifact_id=?",
            (legacy_published_id,),
        )


def test_v2_artifact_inventory_foreign_keys_and_constraints(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    migration_dir = (
        Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    )

    assert initialize_database(settings, migrations_directory=migration_dir) == 2

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        experiment_id = "77777777-7777-4777-8777-777777777777"
        bundle_id = "88888888-8888-4888-8888-888888888888"
        connection.execute(
            "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, 'queued', 'base_grid', '{}', ?, 1, 1, 0, 1)",
            (experiment_id, "1" * 64),
        )
        attempt_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
        _insert_attempt(connection, attempt_id, experiment_id, 1)
        connection.execute(
            "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, bundle_manifest_sha256, created_at_ms, published_at_ms) VALUES (?, ?, ?, 'run/staging', 'staging', NULL, 1, NULL)",
            (bundle_id, experiment_id, attempt_id),
        )

        connection.execute(
            "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'experiment.json', 'experiment_manifest', 10, 'sha256', ?, 'valid', 1)",
            ("99999999-9999-4999-8999-999999999999", bundle_id, "a" * 64),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, 'missing-bundle', 'missing.json', 'status', 1, 'sha256', ?, 'valid', 1)",
                ("12121212-1212-4212-8212-121212121212", "b" * 64),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'bad-role', 'unsupported', 1, 'sha256', ?, 'valid', 1)",
                ("13131313-1313-4313-8313-131313131313", bundle_id, "b" * 64),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'bad-state', 'status', 1, 'sha256', ?, 'unapproved', 1)",
                ("14141414-1414-4414-8414-141414141414", bundle_id, "b" * 64),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'experiment.json', 'experiment_manifest', 11, 'sha256', ?, 'valid', 1)",
                ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", bundle_id, "b" * 64),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'records.jsonl', 'records_jsonl', -1, 'sha256', ?, 'valid', 1)",
                ("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", bundle_id, "c" * 64),
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, 'status.json', 'status', 1, 'sha256', 'not-a-digest', 'valid', 1)",
                ("cccccccc-cccc-4ccc-8ccc-cccccccccccc", bundle_id),
            )


def test_v2_evidence_storage_classes_reject_blobs_and_reals_on_insert_and_update(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    attempt_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    bundle_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    file_id = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"

    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        connection.execute(
            "INSERT INTO execution_attempts "
            "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
            "process_creation_filetime, process_creation_observed_at_ms) "
            "VALUES (?, ?, 1, 'owner', 'unknown', '0123456789ABCDEF', 1)",
            (attempt_id, experiment_id),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts "
                "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
                "process_creation_filetime) VALUES (?, ?, 2, 'owner', 'unknown', ?)",
                (
                    "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
                    experiment_id,
                    sqlite3.Binary(b"0123456789ABCDEF"),
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts "
                "(attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, "
                "launch_failure_evidence_ref) VALUES (?, ?, 3, 'owner', 'unknown', ?)",
                (
                    "ffffffff-ffff-4fff-8fff-ffffffffffff",
                    experiment_id,
                    sqlite3.Binary(b"evidence-ref"),
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE execution_attempts SET process_creation_filetime=? WHERE attempt_id=?",
                (sqlite3.Binary(b"FEDCBA9876543210"), attempt_id),
            )

        connection.execute(
            "INSERT INTO artifact_bundles "
            "(artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) "
            "VALUES (?, ?, ?, 'bundle/type-test', 'staging', 1)",
            (bundle_id, experiment_id, attempt_id),
        )
        file_insert = (
            "INSERT INTO artifact_files "
            "(artifact_file_id, bundle_id, relative_path, file_role, size_bytes, "
            "digest_algorithm, digest_hex, validation_state, observed_at_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        valid_file = (
            file_id,
            bundle_id,
            "status.json",
            "status",
            1,
            "sha256",
            "a" * 64,
            "valid",
            1,
        )
        connection.execute(file_insert, valid_file)
        assert connection.execute(
            "SELECT typeof(relative_path), typeof(file_role), typeof(size_bytes), "
            "typeof(digest_algorithm), typeof(digest_hex), typeof(observed_at_ms) "
            "FROM artifact_files WHERE artifact_file_id=?",
            (file_id,),
        ).fetchone() == ("text", "text", "integer", "text", "text", "integer")

        invalid_files = (
            ("size_bytes", 1.5),
            ("digest_hex", sqlite3.Binary(b"a" * 64)),
            ("relative_path", sqlite3.Binary(b"blob/path")),
            ("file_role", sqlite3.Binary(b"status")),
            ("digest_algorithm", sqlite3.Binary(b"sha256")),
            ("validation_state", sqlite3.Binary(b"valid")),
            ("observed_at_ms", 1.5),
        )
        for number, (column, bad_value) in enumerate(invalid_files, 10):
            values = list(valid_file)
            values[0] = f"eeeeeeee-eeee-4eee-8eee-{number:012d}"
            values[2] = f"invalid/{number}"
            column_index = {
                "relative_path": 2,
                "file_role": 3,
                "size_bytes": 4,
                "digest_algorithm": 5,
                "digest_hex": 6,
                "validation_state": 7,
                "observed_at_ms": 8,
            }[column]
            values[column_index] = bad_value
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(file_insert, tuple(values))

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE artifact_files SET digest_hex=? WHERE artifact_file_id=?",
                (sqlite3.Binary(b"b" * 64), file_id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE artifact_files SET size_bytes=1.5 WHERE artifact_file_id=?",
                (file_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO recovery_events "
                "(recovery_event_id, experiment_id, new_recovery_classification, "
                "new_evidence_ref, corrected_entity, subsystem_actor, reason_code, observed_at_ms) "
                "VALUES (?, ?, 'unknown', ?, 'experiment', 'storage', 'test', 1)",
                (
                    "ffffffff-ffff-4fff-8fff-ffffffffffff",
                    experiment_id,
                    sqlite3.Binary(b"evidence-reference"),
                ),
            )


def test_v2_recovery_events_reject_all_replacement_and_mutation_paths(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    migration_dir = (
        Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    )

    assert initialize_database(settings, migrations_directory=migration_dir) == 2

    with connection_factory(settings) as connection:
        experiment_id = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
        event_id = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        connection.execute(
            "INSERT INTO experiments (experiment_id, status, workflow, manifest_json, manifest_sha256, created_at_ms, updated_at_ms, run_index, run_count) VALUES (?, 'queued', 'base_grid', '{}', ?, 1, 1, 0, 1)",
            (experiment_id, "d" * 64),
        )
        insert = (
            "INSERT INTO recovery_events (recovery_event_id, experiment_id, attempt_id, bundle_id, "
            "previous_recovery_classification, new_recovery_classification, previous_belief_ref, "
            "new_evidence_ref, corrected_entity, corrected_state, subsystem_actor, reason_code, observed_at_ms) "
            "VALUES (?, ?, NULL, NULL, 'previous', ?, 'old-evidence', 'startup-observation', "
            "'experiment', 'queued', 'startup-reconciler', ?, 1)"
        )
        connection.execute(
            insert, (event_id, experiment_id, "unknown", "prior-state-unverified")
        )
        original = connection.execute(
            "SELECT * FROM recovery_events WHERE recovery_event_id=?", (event_id,)
        ).fetchone()

        rejected_operations = (
            (
                "ordinary duplicate INSERT",
                insert,
                (event_id, experiment_id, "replacement", "replacement-reason"),
            ),
            (
                "INSERT OR REPLACE",
                insert.replace("INSERT INTO", "INSERT OR REPLACE INTO"),
                (event_id, experiment_id, "replacement", "replacement-reason"),
            ),
            (
                "REPLACE INTO",
                insert.replace("INSERT INTO", "REPLACE INTO"),
                (event_id, experiment_id, "replacement", "replacement-reason"),
            ),
        )
        for _label, statement, parameters in rejected_operations:
            with pytest.raises(sqlite3.IntegrityError):
                connection.execute(statement, parameters)
            assert (
                connection.execute(
                    "SELECT * FROM recovery_events WHERE recovery_event_id=?",
                    (event_id,),
                ).fetchone()
                == original
            )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE recovery_events SET reason_code='changed' WHERE recovery_event_id=?",
                (event_id,),
            )
        assert (
            connection.execute(
                "SELECT * FROM recovery_events WHERE recovery_event_id=?", (event_id,)
            ).fetchone()
            == original
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "DELETE FROM recovery_events WHERE recovery_event_id=?",
                (event_id,),
            )
        assert (
            connection.execute(
                "SELECT * FROM recovery_events WHERE recovery_event_id=?", (event_id,)
            ).fetchone()
            == original
        )


def test_v2_migration_failure_rolls_back_populated_v1_database(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "11111111-1111-4111-8111-111111111111"
    _insert_experiment(connection, experiment_id)
    _insert_attempt(
        connection,
        "22222222-2222-4222-8222-222222222222",
        experiment_id,
        1,
        "running",
    )
    connection.execute(
        "INSERT INTO artifact_bundles (artifact_id, experiment_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, 'before/migration', 'staging', 3)",
        ("33333333-3333-4333-8333-333333333333", experiment_id),
    )
    expected_attempt = connection.execute("SELECT * FROM execution_attempts").fetchall()
    expected_bundle = connection.execute("SELECT * FROM artifact_bundles").fetchall()
    before_state = _v1_state_snapshot(connection)
    connection.close()

    migration_dir = tmp_path / "migration-failure"
    migration_dir.mkdir()
    source_migrations = (
        Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    )
    (migration_dir / "0001_initial.sql").write_text(
        (source_migrations / "0001_initial.sql").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    migration_2 = (source_migrations / "0002_lifecycle_evidence.sql").read_text(
        encoding="utf-8"
    )
    (migration_dir / "0002_lifecycle_evidence.sql").write_text(
        migration_2 + "\nTHIS IS INVALID SQL;\n", encoding="utf-8"
    )

    with pytest.raises(MigrationError, match="migration failed"):
        initialize_database(settings, migrations_directory=migration_dir)

    with connection_factory(settings) as rolled_back:
        assert rolled_back.execute("PRAGMA user_version").fetchone() == (1,)
        assert {
            row[0]
            for row in rolled_back.execute(
                "SELECT name FROM sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        } == {"experiments", "artifact_bundles", "execution_attempts"}
        assert (
            rolled_back.execute("SELECT * FROM execution_attempts").fetchall()
            == expected_attempt
        )
        assert (
            rolled_back.execute("SELECT * FROM artifact_bundles").fetchall()
            == expected_bundle
        )
        assert (
            rolled_back.execute(
                "SELECT name FROM sqlite_schema WHERE name IN ('execution_attempts_v2', 'artifact_bundles_v2')"
            ).fetchall()
            == []
        )
        assert rolled_back.execute("PRAGMA foreign_key_check").fetchall() == []
        assert _v1_state_snapshot(rolled_back) == before_state


@pytest.mark.parametrize(
    "extra_object_sql",
    [
        "CREATE INDEX extra_attempt_owner ON execution_attempts(owner_instance_id)",
        "CREATE TRIGGER extra_attempt_trigger AFTER UPDATE ON execution_attempts BEGIN SELECT 1; END",
    ],
)
def test_v1_noncanonical_rebuild_object_rejected_without_mutation(
    tmp_path: Path, extra_object_sql: str
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "11111111-1111-4111-8111-111111111111"
    _insert_experiment(connection, experiment_id)
    _insert_attempt(
        connection,
        "22222222-2222-4222-8222-222222222222",
        experiment_id,
        1,
    )
    connection.execute(extra_object_sql)
    before_objects = connection.execute(
        "SELECT type, name, tbl_name, sql FROM sqlite_schema "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
    ).fetchall()
    before_experiments = connection.execute("SELECT * FROM experiments").fetchall()
    before_attempts = connection.execute("SELECT * FROM execution_attempts").fetchall()
    before_bundles = connection.execute("SELECT * FROM artifact_bundles").fetchall()
    connection.close()

    with pytest.raises(MigrationError, match="noncanonical schema objects"):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert unchanged.execute("PRAGMA user_version").fetchone() == (1,)
        assert (
            unchanged.execute(
                "SELECT type, name, tbl_name, sql FROM sqlite_schema "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()
            == before_objects
        )
        assert (
            unchanged.execute("SELECT * FROM experiments").fetchall()
            == before_experiments
        )
        assert (
            unchanged.execute("SELECT * FROM execution_attempts").fetchall()
            == before_attempts
        )
        assert (
            unchanged.execute("SELECT * FROM artifact_bundles").fetchall()
            == before_bundles
        )


@pytest.mark.parametrize(
    "table_name,extra_column,column_value",
    [
        ("execution_attempts", "extra_attempt_note", "non-null-attempt-data"),
        ("artifact_bundles", "extra_bundle_note", "non-null-bundle-data"),
    ],
)
def test_v1_extra_rebuild_column_rejected_without_data_loss(
    tmp_path: Path, table_name: str, extra_column: str, column_value: str
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    _insert_experiment(connection, experiment_id)
    _insert_attempt(
        connection,
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        experiment_id,
        1,
    )
    connection.execute(
        "INSERT INTO artifact_bundles "
        "(artifact_id, experiment_id, relative_path, bundle_state, created_at_ms) "
        "VALUES ('cccccccc-cccc-4ccc-8ccc-cccccccccccc', ?, 'legacy/bundle', 'staging', 1)",
        (experiment_id,),
    )
    connection.execute(f'ALTER TABLE "{table_name}" ADD COLUMN "{extra_column}" TEXT')
    connection.execute(f'UPDATE "{table_name}" SET "{extra_column}"=?', (column_value,))
    before_state = _v1_state_snapshot(connection)
    connection.close()

    with pytest.raises(MigrationError, match="noncanonical columns"):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert _v1_state_snapshot(unchanged) == before_state
        assert unchanged.execute(
            f'SELECT "{extra_column}" FROM "{table_name}"'
        ).fetchone() == (column_value,)
        assert (
            unchanged.execute(
                "SELECT name FROM sqlite_schema WHERE name IN "
                "('execution_attempts_v2', 'artifact_bundles_v2')"
            ).fetchall()
            == []
        )


@pytest.mark.parametrize(
    "layout_change",
    ["attempt-number-default", "attempt-process-column-order"],
)
def test_v1_noncanonical_default_or_column_order_rejected_without_mutation(
    tmp_path: Path, layout_change: str
) -> None:
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "fairtriage_api"
        / "migrations"
        / "0001_initial.sql"
    )
    migration_sql = migration_path.read_text(encoding="utf-8")
    if layout_change == "attempt-number-default":
        canonical = (
            "attempt_number INTEGER NOT NULL\n        CHECK (attempt_number >= 1)"
        )
        malformed = "attempt_number INTEGER NOT NULL DEFAULT 1\n        CHECK (attempt_number >= 1)"
    else:
        canonical = (
            "process_id INTEGER\n"
            "        CHECK (process_id IS NULL OR process_id >= 1),\n"
            "    process_started_at_ms INTEGER\n"
            "        CHECK (process_started_at_ms IS NULL OR process_started_at_ms >= 0),"
        )
        malformed = (
            "process_started_at_ms INTEGER\n"
            "        CHECK (process_started_at_ms IS NULL OR process_started_at_ms >= 0),\n"
            "    process_id INTEGER\n"
            "        CHECK (process_id IS NULL OR process_id >= 1),"
        )
    malformed_sql = migration_sql.replace(canonical, malformed, 1)
    assert malformed_sql != migration_sql

    settings = _settings(tmp_path)
    connection = _create_v1_database(settings, malformed_sql)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    _insert_experiment(connection, experiment_id)
    _insert_attempt(
        connection,
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        experiment_id,
        1,
    )
    before_state = _v1_state_snapshot(connection)
    connection.close()

    with pytest.raises(MigrationError, match="noncanonical columns"):
        initialize_database(settings)
    with connection_factory(settings) as unchanged:
        assert _v1_state_snapshot(unchanged) == before_state


@pytest.mark.parametrize(
    "dependency_sql",
    [
        "CREATE VIEW attempt_dependency AS SELECT attempt_id FROM execution_attempts",
        "CREATE TRIGGER experiment_attempt_dependency AFTER UPDATE ON experiments "
        "BEGIN SELECT count(*) FROM execution_attempts; END",
        "CREATE TABLE dependent_attempts (attempt_id TEXT "
        "REFERENCES execution_attempts(attempt_id))",
    ],
)
def test_v1_dependent_schema_objects_rejected_without_mutation(
    tmp_path: Path, dependency_sql: str
) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    _insert_experiment(connection, experiment_id)
    _insert_attempt(
        connection,
        "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        experiment_id,
        1,
    )
    connection.execute(dependency_sql)
    before_state = _v1_state_snapshot(connection)
    connection.close()

    with pytest.raises(MigrationError, match="noncanonical schema objects"):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert _v1_state_snapshot(unchanged) == before_state
        assert (
            unchanged.execute(
                "SELECT name FROM sqlite_schema WHERE name IN "
                "('execution_attempts_v2', 'artifact_bundles_v2')"
            ).fetchall()
            == []
        )


def test_migration_discovery_is_contiguous(tmp_path: Path) -> None:
    migration_dir = (
        Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    )
    migrations = discover_migrations(migration_dir)
    assert tuple(version for version, _filename, _sql in migrations) == (1, 2)

    bad_dir = tmp_path / "bad-migrations"
    bad_dir.mkdir()
    (bad_dir / "0001_initial.sql").write_text(
        "CREATE TABLE first(value INTEGER);", encoding="utf-8"
    )
    (bad_dir / "0003_third.sql").write_text(
        "CREATE TABLE third(value INTEGER);", encoding="utf-8"
    )
    with pytest.raises(MigrationError, match="contiguous"):
        discover_migrations(bad_dir)


def test_version_one_schema_is_accepted_before_upgrade(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    connection = _create_v1_database(settings)
    try:
        _validate_database_schema(connection, 1)
    finally:
        connection.close()


def test_version_two_schema_is_accepted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert initialize_database(settings) == 2
    with connection_factory(settings) as connection:
        _validate_database_schema(connection, 2)


def test_version_two_missing_table_or_column_is_rejected(tmp_path: Path) -> None:
    table_settings = _settings(tmp_path / "missing-table")
    initialize_database(table_settings)
    with connection_factory(table_settings) as connection:
        connection.execute("DROP TABLE recovery_events")
    with pytest.raises(MigrationError, match="missing required tables"):
        initialize_database(table_settings)

    column_settings = _settings(tmp_path / "missing-column")
    initialize_database(column_settings)
    with connection_factory(column_settings) as connection:
        connection.execute("ALTER TABLE artifact_files DROP COLUMN observed_at_ms")
    with pytest.raises(MigrationError, match="missing column observed_at_ms"):
        initialize_database(column_settings)


@pytest.mark.parametrize(
    "collation_case", ["line-comment", "block-comment", "unrelated-column"]
)
def test_v2_validator_rejects_spoofed_filetime_collation(
    tmp_path: Path, collation_case: str
) -> None:
    source_dir = Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    migration_one = (source_dir / "0001_initial.sql").read_text(encoding="utf-8")
    migration_two = (source_dir / "0002_lifecycle_evidence.sql").read_text(
        encoding="utf-8"
    )
    declaration = "process_creation_filetime TEXT COLLATE BINARY\n"
    if collation_case == "line-comment":
        replacement = (
            "process_creation_filetime TEXT COLLATE NOCASE "
            "-- process_creation_filetime TEXT COLLATE BINARY\n"
        )
    elif collation_case == "block-comment":
        replacement = (
            "process_creation_filetime TEXT COLLATE NOCASE "
            "/* process_creation_filetime TEXT COLLATE BINARY */\n"
        )
    else:
        replacement = "process_creation_filetime TEXT COLLATE NOCASE\n"
    malformed = migration_two.replace(declaration, replacement, 1)
    if collation_case == "unrelated-column":
        malformed = malformed.replace(
            "ended_at_ms INTEGER CHECK (ended_at_ms IS NULL OR ended_at_ms >= 0),",
            "ended_at_ms INTEGER CHECK (ended_at_ms IS NULL OR ended_at_ms >= 0),\n"
            "    filetime_decoy TEXT COLLATE BINARY,",
            1,
        )
    assert malformed != migration_two

    settings = _settings(tmp_path / collation_case)
    migration_dir = tmp_path / f"{collation_case}-migrations"
    migration_dir.mkdir()
    (migration_dir / "0001_initial.sql").write_text(migration_one, encoding="utf-8")
    (migration_dir / "0002_lifecycle_evidence.sql").write_text(
        malformed, encoding="utf-8"
    )

    with pytest.raises(MigrationError, match="FILETIME column lacks BINARY collation"):
        initialize_database(settings, migrations_directory=migration_dir)
    with connection_factory(settings) as rolled_back:
        assert rolled_back.execute("PRAGMA user_version").fetchone() == (0,)
        assert (
            rolled_back.execute(
                "SELECT name FROM sqlite_schema WHERE name='execution_attempts'"
            ).fetchone()
            is None
        )


def test_v2_validator_accepts_actual_filetime_binary_collation(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert initialize_database(settings) == 2
    with connection_factory(settings) as connection:
        _validate_database_schema(connection, 2)


def test_v2_filetime_index_requires_binary_collation(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    with connection_factory(settings) as connection:
        connection.execute("DROP INDEX idx_execution_attempts_process_filetime")
        connection.execute(
            "CREATE INDEX idx_execution_attempts_process_filetime "
            "ON execution_attempts(process_creation_filetime COLLATE NOCASE, attempt_id)"
        )
    with pytest.raises(MigrationError, match="incompatible collations"):
        initialize_database(settings)


def test_version_two_canonical_trigger_inventory_is_accepted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    expected = {
        "trg_execution_attempts_evidence_insert",
        "trg_execution_attempts_evidence_update",
        "trg_execution_attempts_numeric_insert",
        "trg_execution_attempts_numeric_update",
        "trg_artifact_bundles_require_attempt_insert",
        "trg_artifact_bundles_keep_attempt_update",
        "trg_artifact_bundles_publication_insert",
        "trg_artifact_bundles_publication_update",
        "prevent_recovery_event_duplicate_insert",
        "prevent_recovery_event_update",
        "prevent_recovery_event_delete",
    }
    with connection_factory(settings) as connection:
        actual = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_schema WHERE type='trigger'"
            )
        }
        assert actual == expected
        _validate_database_schema(connection, 2)


def test_version_two_extra_trigger_is_rejected_without_schema_mutation(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    with connection_factory(settings) as connection:
        connection.execute(
            "CREATE TRIGGER unexpected_v2_trigger AFTER UPDATE ON experiments "
            "BEGIN SELECT 1; END"
        )
        before = connection.execute(
            "SELECT name, tbl_name, sql FROM sqlite_schema "
            "WHERE type='trigger' ORDER BY name"
        ).fetchall()

    with pytest.raises(
        MigrationError, match="unexpected trigger unexpected_v2_trigger"
    ):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert (
            unchanged.execute(
                "SELECT name, tbl_name, sql FROM sqlite_schema "
                "WHERE type='trigger' ORDER BY name"
            ).fetchall()
            == before
        )
        assert unchanged.execute("PRAGMA user_version").fetchone() == (2,)


def test_version_two_altered_required_trigger_is_rejected_without_schema_mutation(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    with connection_factory(settings) as connection:
        connection.execute("DROP TRIGGER trg_execution_attempts_numeric_insert")
        connection.execute(
            "CREATE TRIGGER trg_execution_attempts_numeric_insert "
            "BEFORE INSERT ON execution_attempts "
            "BEGIN SELECT RAISE(ABORT, 'altered numeric guard'); END"
        )
        before = connection.execute(
            "SELECT name, tbl_name, sql FROM sqlite_schema "
            "WHERE type='trigger' ORDER BY name"
        ).fetchall()

    with pytest.raises(
        MigrationError,
        match="incompatible trigger trg_execution_attempts_numeric_insert",
    ):
        initialize_database(settings)

    with connection_factory(settings) as unchanged:
        assert (
            unchanged.execute(
                "SELECT name, tbl_name, sql FROM sqlite_schema "
                "WHERE type='trigger' ORDER BY name"
            ).fetchall()
            == before
        )
        assert unchanged.execute("PRAGMA user_version").fetchone() == (2,)


def test_version_two_missing_index_or_trigger_is_rejected(tmp_path: Path) -> None:
    index_settings = _settings(tmp_path / "missing-index")
    initialize_database(index_settings)
    with connection_factory(index_settings) as connection:
        connection.execute("DROP INDEX idx_recovery_events_attempt")
    with pytest.raises(MigrationError, match="index idx_recovery_events_attempt"):
        initialize_database(index_settings)

    trigger_settings = _settings(tmp_path / "missing-trigger")
    initialize_database(trigger_settings)
    with connection_factory(trigger_settings) as connection:
        connection.execute("DROP TRIGGER prevent_recovery_event_delete")
    with pytest.raises(MigrationError, match="trigger prevent_recovery_event_delete"):
        initialize_database(trigger_settings)


@pytest.mark.parametrize(
    "comment_form,replacement",
    [
        (
            "line",
            "attempt_number INTEGER NOT NULL -- CHECK (attempt_number >= 1)\n    ,",
        ),
        (
            "block",
            "attempt_number INTEGER NOT NULL /* CHECK (attempt_number >= 1) */ ,",
        ),
    ],
)
def test_v2_validator_rejects_check_expression_only_in_comment(
    tmp_path: Path, comment_form: str, replacement: str
) -> None:
    source_dir = Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    migration_one = (source_dir / "0001_initial.sql").read_text(encoding="utf-8")
    migration_two = (source_dir / "0002_lifecycle_evidence.sql").read_text(
        encoding="utf-8"
    )
    original = "attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),"
    malformed = migration_two.replace(original, replacement, 1)
    assert malformed != migration_two

    settings = _settings(tmp_path / comment_form)
    migration_dir = tmp_path / f"{comment_form}-migrations"
    migration_dir.mkdir()
    (migration_dir / "0001_initial.sql").write_text(migration_one, encoding="utf-8")
    (migration_dir / "0002_lifecycle_evidence.sql").write_text(
        malformed, encoding="utf-8"
    )

    with pytest.raises(MigrationError, match="CHECK constraints"):
        initialize_database(settings, migrations_directory=migration_dir)
    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA user_version").fetchone() == (0,)
        assert (
            connection.execute(
                "SELECT name FROM sqlite_schema WHERE name='execution_attempts'"
            ).fetchone()
            is None
        )


def test_version_two_altered_check_and_foreign_key_mapping_fail_closed(
    tmp_path: Path,
) -> None:
    source_dir = Path(__file__).resolve().parents[1] / "fairtriage_api" / "migrations"
    migration_one = (source_dir / "0001_initial.sql").read_text(encoding="utf-8")
    migration_two = (source_dir / "0002_lifecycle_evidence.sql").read_text(
        encoding="utf-8"
    )
    bad_check = migration_two.replace(
        "attempt_state IN ('claimed', 'running', 'launch_failed', 'stopped', 'unknown')",
        "attempt_state IN ('claimed')",
        1,
    )
    bad_foreign_key = migration_two.replace(
        "FOREIGN KEY (experiment_id, attempt_id)\n        REFERENCES execution_attempts(experiment_id, attempt_id) ON DELETE RESTRICT",
        "FOREIGN KEY (attempt_id) REFERENCES execution_attempts(attempt_id) ON DELETE RESTRICT",
        1,
    )
    assert bad_check != migration_two
    assert bad_foreign_key != migration_two

    for name, migration_sql, expected_error in (
        ("bad-check", bad_check, "CHECK constraints"),
        ("bad-fk", bad_foreign_key, "foreign-key mappings for artifact_bundles"),
    ):
        settings = _settings(tmp_path / name)
        migration_dir = tmp_path / f"{name}-migrations"
        migration_dir.mkdir()
        (migration_dir / "0001_initial.sql").write_text(migration_one, encoding="utf-8")
        (migration_dir / "0002_lifecycle_evidence.sql").write_text(
            migration_sql, encoding="utf-8"
        )
        with pytest.raises(MigrationError, match=expected_error):
            initialize_database(settings, migrations_directory=migration_dir)
        with connection_factory(settings) as connection:
            assert connection.execute("PRAGMA user_version").fetchone() == (0,)
            assert (
                connection.execute(
                    "SELECT name FROM sqlite_schema WHERE name='execution_attempts'"
                ).fetchone()
                is None
            )


def test_version_two_foreign_key_violations_fail_validation(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    with connection_factory(settings) as connection:
        connection.execute("PRAGMA foreign_keys = OFF")
        connection.execute(
            "INSERT INTO recovery_events (recovery_event_id, experiment_id, new_recovery_classification, new_evidence_ref, corrected_entity, subsystem_actor, reason_code, observed_at_ms) VALUES (?, 'missing-experiment', 'uncertain', 'evidence', 'experiment', 'storage', 'test', 1)",
            ("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",),
        )
        connection.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(MigrationError, match="foreign-key violations"):
            _validate_database_schema(connection, 2)


def test_migration_0001_remains_byte_for_byte_unchanged() -> None:
    migration_path = (
        Path(__file__).resolve().parents[1]
        / "fairtriage_api"
        / "migrations"
        / "0001_initial.sql"
    )
    import hashlib

    assert hashlib.sha256(migration_path.read_bytes()).hexdigest().upper() == (
        "C1200D44806AEAA2A355C380110C14DA29F9A1D520747476EB56498B3E9A973C"
    )


@pytest.mark.parametrize(
    "value,expected",
    [
        (0, "0000000000000000"),
        (1, "0000000000000001"),
        ((1 << 63) - 1, "7FFFFFFFFFFFFFFF"),
        (1 << 63, "8000000000000000"),
        ((1 << 64) - 1, "FFFFFFFFFFFFFFFF"),
    ],
)
def test_filetime_unsigned_round_trip_and_boundaries(value: int, expected: str) -> None:
    encoded = _filetime_to_text(value)
    assert encoded == expected
    assert _filetime_from_text(encoded) == value


@pytest.mark.parametrize("value", [True, False, 1.0, -1, 1 << 64, "1"])
def test_filetime_encoder_rejects_invalid_numeric_inputs(value: object) -> None:
    with pytest.raises(ValueError):
        _filetime_to_text(value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value",
    [
        "",
        "0123456789ABCDE",
        "0123456789ABCDEFF",
        "0123456789abcdef",
        "0123456789ABCDEG",
    ],
)
def test_filetime_decoder_rejects_noncanonical_values(value: str) -> None:
    with pytest.raises(ValueError):
        _filetime_from_text(value)


def test_filetime_binary_order_matches_unsigned_numeric_order(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    values = [0, 1, (1 << 63) - 1, 1 << 63, (1 << 64) - 1]
    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        for number, value in enumerate(values, 1):
            connection.execute(
                "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, process_id, process_creation_filetime, process_creation_observed_at_ms, creation_outcome) VALUES (?, ?, ?, 'owner', 'unknown', ?, ?, 1, 'created')",
                (
                    f"bbbbbbbb-bbbb-4bbb-8bbb-{number:012d}",
                    experiment_id,
                    number,
                    number,
                    _filetime_to_text(value),
                ),
            )
        ordered = connection.execute(
            "SELECT process_creation_filetime FROM execution_attempts ORDER BY process_creation_filetime COLLATE BINARY, attempt_id"
        ).fetchall()
    assert [_filetime_from_text(row[0]) for row in ordered] == sorted(values)


def test_all_approved_attempt_states_are_accepted(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        for number, state in enumerate(
            ("claimed", "running", "launch_failed", "stopped", "unknown"), 1
        ):
            attempt_id = f"cccccccc-cccc-4ccc-8ccc-{number:012d}"
            if state == "launch_failed":
                connection.execute(
                    "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_creation_observed_at_ms, launch_failure_code, launch_failure_evidence_ref) VALUES (?, ?, ?, 'owner', ?, 'proven_no_child', 2, 'launch-failure', 'evidence:authoritative-no-child')",
                    (attempt_id, experiment_id, number, state),
                )
            elif state == "running":
                connection.execute(
                    "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms) VALUES (?, ?, ?, 'owner', ?, 'created', 1001, '0000000000000001', 1)",
                    (attempt_id, experiment_id, number, state),
                )
            elif state == "stopped":
                connection.execute(
                    "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state, creation_outcome, process_id, process_creation_filetime, process_creation_observed_at_ms, wait_outcome, exit_code, direct_exit_observed_at_ms) VALUES (?, ?, ?, 'owner', ?, 'created', 1002, '0000000000000002', 1, 'exited', 0, 2)",
                    (attempt_id, experiment_id, number, state),
                )
            else:
                connection.execute(
                    "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state) VALUES (?, ?, ?, 'owner', ?)",
                    (attempt_id, experiment_id, number, state),
                )
        assert connection.execute(
            "SELECT attempt_state FROM execution_attempts ORDER BY attempt_number"
        ).fetchall() == [
            (state,)
            for state in ("claimed", "running", "launch_failed", "stopped", "unknown")
        ]
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO execution_attempts (attempt_id, experiment_id, attempt_number, owner_instance_id, attempt_state) VALUES ('dddddddd-dddd-4ddd-8ddd-dddddddddddd', ?, 6, 'owner', 'running')",
                (experiment_id,),
            )
        attempt_columns = {
            row[1]
            for row in connection.execute("PRAGMA table_info(execution_attempts)")
        }
        assert "process_tree_stopped" not in attempt_columns


def test_new_artifact_bundle_requires_same_experiment_attempt(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    first_experiment = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    second_experiment = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    first_attempt = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    second_attempt = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
    with connection_factory(settings) as connection:
        _insert_experiment(connection, first_experiment)
        _insert_experiment(connection, second_experiment)
        _insert_attempt(connection, first_attempt, first_experiment, 1)
        _insert_attempt(connection, second_attempt, first_experiment, 2)
        connection.execute(
            "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'attempt-1', 'staging', 1)",
            ("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee", first_experiment, first_attempt),
        )
        connection.execute(
            "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'attempt-2', 'staging', 1)",
            ("ffffffff-ffff-4fff-8fff-ffffffffffff", first_experiment, second_attempt),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'cross-experiment', 'staging', 1)",
                (
                    "12121212-1212-4212-8212-121212121212",
                    second_experiment,
                    first_attempt,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, NULL, 'unassigned', 'staging', 1)",
                ("13131313-1313-4313-8313-131313131313", first_experiment),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'duplicate-pair', 'staging', 1)",
                (
                    "14141414-1414-4414-8414-141414141414",
                    first_experiment,
                    first_attempt,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "UPDATE artifact_bundles SET attempt_id=NULL WHERE artifact_id=?",
                ("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",),
            )


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/absolute/file",
        "C:/absolute/file",
        "C:\\absolute\\file",
        "\\\\server\\share",
        "../escape",
        "a/../escape",
        "a\\..\\escape",
    ],
)
def test_artifact_inventory_rejects_unsafe_relative_paths(
    tmp_path: Path, path: str
) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    attempt_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    bundle_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        _insert_attempt(connection, attempt_id, experiment_id, 1)
        connection.execute(
            "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'bundle', 'staging', 1)",
            (bundle_id, experiment_id, attempt_id),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO artifact_files (artifact_file_id, bundle_id, relative_path, file_role, size_bytes, digest_algorithm, digest_hex, validation_state, observed_at_ms) VALUES (?, ?, ?, 'status', 0, 'sha256', ?, 'pending', 1)",
                ("dddddddd-dddd-4ddd-8ddd-dddddddddddd", bundle_id, path, "0" * 64),
            )


def test_recovery_optional_links_must_match_experiment(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)
    experiment_id = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
    other_experiment = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    attempt_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    with connection_factory(settings) as connection:
        _insert_experiment(connection, experiment_id)
        _insert_experiment(connection, other_experiment)
        _insert_attempt(connection, attempt_id, other_experiment, 1)
        bundle_id = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
        connection.execute(
            "INSERT INTO artifact_bundles (artifact_id, experiment_id, attempt_id, relative_path, bundle_state, created_at_ms) VALUES (?, ?, ?, 'other/bundle', 'staging', 1)",
            (bundle_id, other_experiment, attempt_id),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO recovery_events (recovery_event_id, experiment_id, attempt_id, new_recovery_classification, new_evidence_ref, corrected_entity, subsystem_actor, reason_code, observed_at_ms) VALUES (?, ?, ?, 'unknown', 'evidence', 'attempt', 'storage', 'test', 1)",
                ("dddddddd-dddd-4ddd-8ddd-dddddddddddd", experiment_id, attempt_id),
            )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "INSERT INTO recovery_events (recovery_event_id, experiment_id, bundle_id, new_recovery_classification, new_evidence_ref, corrected_entity, subsystem_actor, reason_code, observed_at_ms) VALUES (?, ?, ?, 'unknown', 'evidence', 'bundle', 'storage', 'test', 1)",
                ("ffffffff-ffff-4fff-8fff-ffffffffffff", experiment_id, bundle_id),
            )


def test_busy_timeout_is_bounded(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    initialize_database(settings)

    from fairtriage_api.storage import connection_factory

    with connection_factory(settings) as connection:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
