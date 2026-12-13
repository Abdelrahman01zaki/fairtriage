-- Initial lifecycle metadata schema for FairTriage.
-- Scientific results remain in B1 artifact files, outside SQLite.

CREATE TABLE experiments (
    experiment_id TEXT PRIMARY KEY
        CHECK (experiment_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    status TEXT NOT NULL
        CHECK (status IN ('queued', 'running', 'cancel_requested', 'completed', 'failed', 'cancelled', 'timed_out', 'interrupted')),
    workflow TEXT NOT NULL
        CHECK (workflow IN ('base_grid', 'specialty_grid', 'repositioning_grid')),
    manifest_json TEXT NOT NULL CHECK (length(manifest_json) > 0),
    manifest_sha256 TEXT NOT NULL
        CHECK (length(manifest_sha256) = 64 AND manifest_sha256 NOT GLOB '*[^0-9a-f]*'),
    created_at_ms INTEGER NOT NULL CHECK (created_at_ms >= 0),
    updated_at_ms INTEGER NOT NULL
        CHECK (updated_at_ms >= 0 AND updated_at_ms >= created_at_ms),
    started_at_ms INTEGER CHECK (started_at_ms IS NULL OR started_at_ms >= 0),
    finished_at_ms INTEGER
        CHECK (finished_at_ms IS NULL OR
               (finished_at_ms >= 0 AND
                finished_at_ms >= created_at_ms AND
                (started_at_ms IS NULL OR finished_at_ms >= started_at_ms))),
    cancel_requested_at_ms INTEGER
        CHECK (cancel_requested_at_ms IS NULL OR cancel_requested_at_ms >= 0),
    timed_out_at_ms INTEGER
        CHECK (timed_out_at_ms IS NULL OR timed_out_at_ms >= 0),
    interrupted_at_ms INTEGER
        CHECK (interrupted_at_ms IS NULL OR interrupted_at_ms >= 0),
    run_index INTEGER NOT NULL DEFAULT 0
        CHECK (run_index >= 0 AND run_index <= run_count),
    run_count INTEGER NOT NULL CHECK (run_count >= 1),
    safe_error_code TEXT
        CHECK (safe_error_code IS NULL OR length(safe_error_code) BETWEEN 1 AND 128),
    safe_error_summary TEXT
        CHECK (safe_error_summary IS NULL OR length(safe_error_summary) BETWEEN 1 AND 1024),
    recovery_reason_code TEXT
        CHECK (recovery_reason_code IS NULL OR length(recovery_reason_code) BETWEEN 1 AND 128)
);

CREATE INDEX idx_experiments_status_created
    ON experiments(status, created_at_ms, experiment_id);
CREATE INDEX idx_experiments_status_updated
    ON experiments(status, updated_at_ms);

CREATE TABLE artifact_bundles (
    artifact_id TEXT PRIMARY KEY
        CHECK (artifact_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    experiment_id TEXT NOT NULL UNIQUE
        REFERENCES experiments(experiment_id) ON DELETE RESTRICT,
    relative_path TEXT NOT NULL UNIQUE
        CHECK (length(relative_path) > 0
               AND relative_path NOT GLOB '/*'
               AND relative_path NOT GLOB '*\\..*'),
    bundle_state TEXT NOT NULL
        CHECK (bundle_state IN ('staging', 'published', 'incomplete')),
    bundle_manifest_sha256 TEXT
        CHECK (bundle_manifest_sha256 IS NULL OR
               (length(bundle_manifest_sha256) = 64
                AND bundle_manifest_sha256 NOT GLOB '*[^0-9a-f]*')),
    created_at_ms INTEGER NOT NULL CHECK (created_at_ms >= 0),
    published_at_ms INTEGER
        CHECK (published_at_ms IS NULL OR published_at_ms >= 0)
);

CREATE INDEX idx_artifact_bundles_state
    ON artifact_bundles(bundle_state, created_at_ms);

CREATE TABLE execution_attempts (
    attempt_id TEXT PRIMARY KEY
        CHECK (attempt_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    experiment_id TEXT NOT NULL
        REFERENCES experiments(experiment_id) ON DELETE RESTRICT,
    attempt_number INTEGER NOT NULL
        CHECK (attempt_number >= 1),
    owner_instance_id TEXT NOT NULL
        CHECK (length(owner_instance_id) > 0),
    process_id INTEGER
        CHECK (process_id IS NULL OR process_id >= 1),
    process_started_at_ms INTEGER
        CHECK (process_started_at_ms IS NULL OR process_started_at_ms >= 0),
    attempt_state TEXT NOT NULL
        CHECK (attempt_state IN ('claimed', 'running', 'stopped', 'unknown')),
    claimed_at_ms INTEGER
        CHECK (claimed_at_ms IS NULL OR claimed_at_ms >= 0),
    heartbeat_at_ms INTEGER
        CHECK (heartbeat_at_ms IS NULL OR heartbeat_at_ms >= 0),
    ended_at_ms INTEGER
        CHECK (ended_at_ms IS NULL OR ended_at_ms >= 0),
    UNIQUE (experiment_id, attempt_number)
);

CREATE INDEX idx_execution_attempts_experiment_state
    ON execution_attempts(experiment_id, attempt_state);
CREATE INDEX idx_execution_attempts_owner
    ON execution_attempts(owner_instance_id, attempt_state);
