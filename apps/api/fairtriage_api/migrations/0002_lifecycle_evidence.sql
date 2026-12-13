-- Forward-only lifecycle evidence foundation.
-- SQLite and B1 scientific artifacts remain separate evidence systems.
-- The migration runner applies every statement in one BEGIN IMMEDIATE transaction.

-- Rebuild attempts because the approved state vocabulary extends migration 0001.
-- Copy only columns present in the actual v1 schema. New evidence remains NULL.
CREATE TABLE execution_attempts_v2 (
    attempt_id TEXT PRIMARY KEY
        CHECK (typeof(attempt_id) = 'text' AND
               attempt_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    experiment_id TEXT NOT NULL
        CHECK (typeof(experiment_id) = 'text')
        REFERENCES experiments(experiment_id) ON DELETE RESTRICT,
    attempt_number INTEGER NOT NULL CHECK (attempt_number >= 1),
    owner_instance_id TEXT NOT NULL
        CHECK (typeof(owner_instance_id) = 'text' AND length(owner_instance_id) > 0),
    process_id INTEGER CHECK (process_id IS NULL OR process_id >= 1),
    process_started_at_ms INTEGER
        CHECK (process_started_at_ms IS NULL OR process_started_at_ms >= 0),
    attempt_state TEXT NOT NULL
        CHECK (typeof(attempt_state) = 'text' AND
               attempt_state IN ('claimed', 'running', 'launch_failed', 'stopped', 'unknown')),
    claimed_at_ms INTEGER CHECK (claimed_at_ms IS NULL OR claimed_at_ms >= 0),
    heartbeat_at_ms INTEGER CHECK (heartbeat_at_ms IS NULL OR heartbeat_at_ms >= 0),
    ended_at_ms INTEGER CHECK (ended_at_ms IS NULL OR ended_at_ms >= 0),
    process_creation_filetime TEXT COLLATE BINARY
        CHECK (process_creation_filetime IS NULL OR
               (typeof(process_creation_filetime) = 'text' AND
                length(process_creation_filetime) = 16 AND
                process_creation_filetime NOT GLOB '*[^0-9A-F]*')),
    process_creation_observed_at_ms INTEGER
        CHECK (process_creation_observed_at_ms IS NULL OR
               (typeof(process_creation_observed_at_ms) = 'integer' AND
                process_creation_observed_at_ms >= 0)),
    creation_outcome TEXT
        CHECK (creation_outcome IS NULL OR
               (typeof(creation_outcome) = 'text' AND creation_outcome IN
                ('not_attempted', 'created', 'proven_no_child', 'unknown'))),
    launch_failure_code TEXT
        CHECK (launch_failure_code IS NULL OR
               (typeof(launch_failure_code) = 'text' AND
                length(launch_failure_code) BETWEEN 1 AND 128)),
    launch_failure_evidence_ref TEXT
        CHECK (launch_failure_evidence_ref IS NULL OR
               (typeof(launch_failure_evidence_ref) = 'text' AND
                length(launch_failure_evidence_ref) BETWEEN 1 AND 512)),
    wait_outcome TEXT
        CHECK (wait_outcome IS NULL OR
               (typeof(wait_outcome) = 'text' AND wait_outcome IN
                ('not_waited', 'exited', 'timed_out', 'failed', 'unknown'))),
    exit_code INTEGER
        CHECK (exit_code IS NULL OR
               (typeof(exit_code) = 'integer' AND exit_code BETWEEN 0 AND 4294967295)),
    direct_exit_observed_at_ms INTEGER
        CHECK (direct_exit_observed_at_ms IS NULL OR
               (typeof(direct_exit_observed_at_ms) = 'integer' AND direct_exit_observed_at_ms >= 0)),
    job_assignment_state TEXT
        CHECK (job_assignment_state IS NULL OR
               (typeof(job_assignment_state) = 'text' AND job_assignment_state IN
                ('pending', 'assigned', 'ambiguous', 'unavailable'))),
    job_assignment_observed_at_ms INTEGER
        CHECK (job_assignment_observed_at_ms IS NULL OR
               (typeof(job_assignment_observed_at_ms) = 'integer' AND
                job_assignment_observed_at_ms >= 0)),
    job_active_process_count INTEGER
        CHECK (job_active_process_count IS NULL OR
               (typeof(job_active_process_count) = 'integer' AND
                job_active_process_count >= 0)),
    job_active_process_observed_at_ms INTEGER
        CHECK (job_active_process_observed_at_ms IS NULL OR
               (typeof(job_active_process_observed_at_ms) = 'integer' AND
                job_active_process_observed_at_ms >= 0)),
    cancel_requested_at_ms INTEGER
        CHECK (cancel_requested_at_ms IS NULL OR
               (typeof(cancel_requested_at_ms) = 'integer' AND cancel_requested_at_ms >= 0)),
    cancel_delivery_state TEXT
        CHECK (cancel_delivery_state IS NULL OR
               (typeof(cancel_delivery_state) = 'text' AND cancel_delivery_state IN
                ('not_requested', 'requested', 'delivered', 'failed', 'unknown'))),
    cancel_delivery_observed_at_ms INTEGER
        CHECK (cancel_delivery_observed_at_ms IS NULL OR
               (typeof(cancel_delivery_observed_at_ms) = 'integer' AND
                cancel_delivery_observed_at_ms >= 0)),

    handle_cleanup_state TEXT
        CHECK (handle_cleanup_state IS NULL OR
               (typeof(handle_cleanup_state) = 'text' AND handle_cleanup_state IN
                ('pending', 'succeeded', 'failed', 'unknown'))),
    handle_cleanup_observed_at_ms INTEGER
        CHECK (handle_cleanup_observed_at_ms IS NULL OR
               (typeof(handle_cleanup_observed_at_ms) = 'integer' AND
                handle_cleanup_observed_at_ms >= 0)),
    updated_at_ms INTEGER
        CHECK (updated_at_ms IS NULL OR
               (typeof(updated_at_ms) = 'integer' AND updated_at_ms >= 0)),
    UNIQUE (experiment_id, attempt_number),
    UNIQUE (experiment_id, attempt_id),
    CHECK (creation_outcome IS NULL OR creation_outcome != 'created' OR
           (process_id IS NOT NULL AND process_creation_filetime IS NOT NULL AND
            process_creation_observed_at_ms IS NOT NULL)),
    CHECK (creation_outcome IS NULL OR creation_outcome != 'proven_no_child' OR
           (process_id IS NULL AND process_creation_filetime IS NULL AND
            process_creation_observed_at_ms IS NOT NULL AND
            launch_failure_code IS NOT NULL AND launch_failure_evidence_ref IS NOT NULL)),
    CHECK (attempt_state != 'launch_failed' OR
           (creation_outcome IS 'proven_no_child' AND
            launch_failure_code IS NOT NULL AND launch_failure_evidence_ref IS NOT NULL)),
    CHECK (exit_code IS NULL OR
           (wait_outcome = 'exited' AND direct_exit_observed_at_ms IS NOT NULL)),
    CHECK (direct_exit_observed_at_ms IS NULL OR wait_outcome = 'exited'),
    CHECK (job_assignment_observed_at_ms IS NULL OR job_assignment_state IS NOT NULL),
    CHECK (job_assignment_state IS NULL OR job_assignment_state = 'pending' OR
           job_assignment_observed_at_ms IS NOT NULL),
    CHECK ((job_active_process_count IS NULL) =
           (job_active_process_observed_at_ms IS NULL)),
    CHECK (cancel_delivery_state IS NULL OR cancel_delivery_state != 'not_requested' OR
           cancel_requested_at_ms IS NULL),
    CHECK (cancel_delivery_state IS NULL OR
           cancel_delivery_state NOT IN ('requested', 'delivered', 'failed') OR
           cancel_requested_at_ms IS NOT NULL),
    CHECK (cancel_delivery_state IS NULL OR
           cancel_delivery_state NOT IN ('delivered', 'failed') OR
           cancel_delivery_observed_at_ms IS NOT NULL),
    CHECK (cancel_delivery_observed_at_ms IS NULL OR
           cancel_delivery_state IN ('delivered', 'failed', 'unknown')),
    CHECK (handle_cleanup_observed_at_ms IS NULL OR handle_cleanup_state IS NOT NULL),
    CHECK (handle_cleanup_state IS NULL OR handle_cleanup_state = 'pending' OR
           handle_cleanup_observed_at_ms IS NOT NULL)
);

INSERT INTO execution_attempts_v2 (
    attempt_id, experiment_id, attempt_number, owner_instance_id, process_id,
    process_started_at_ms, attempt_state, claimed_at_ms, heartbeat_at_ms, ended_at_ms
)
SELECT
    attempt_id, experiment_id, attempt_number, owner_instance_id, process_id,
    process_started_at_ms, attempt_state, claimed_at_ms, heartbeat_at_ms, ended_at_ms
FROM execution_attempts;

DROP TABLE execution_attempts;
ALTER TABLE execution_attempts_v2 RENAME TO execution_attempts;

CREATE INDEX idx_execution_attempts_experiment_state
    ON execution_attempts(experiment_id, attempt_state);
CREATE INDEX idx_execution_attempts_owner
    ON execution_attempts(owner_instance_id, attempt_state);
CREATE INDEX idx_execution_attempts_process_filetime
    ON execution_attempts(process_creation_filetime COLLATE BINARY, attempt_id);

-- New running/stopped records need their respective evidence. Legacy rows were
-- copied before these guards and may legitimately lack v2 observations.
CREATE TRIGGER trg_execution_attempts_evidence_insert
BEFORE INSERT ON execution_attempts
WHEN (NEW.attempt_state = 'running' AND
      (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR
       NEW.process_creation_filetime IS NULL OR
       NEW.process_creation_observed_at_ms IS NULL))
  OR (NEW.attempt_state = 'stopped' AND
      (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR
       NEW.process_creation_filetime IS NULL OR NEW.wait_outcome IS NOT 'exited' OR
       NEW.exit_code IS NULL OR NEW.direct_exit_observed_at_ms IS NULL))
BEGIN
    SELECT RAISE(ABORT, 'attempt state requires its independent evidence');
END;

CREATE TRIGGER trg_execution_attempts_evidence_update
BEFORE UPDATE OF attempt_state, creation_outcome, process_id,
    process_creation_filetime, process_creation_observed_at_ms,
    wait_outcome, exit_code, direct_exit_observed_at_ms
ON execution_attempts
WHEN (NEW.attempt_state = 'running' AND
      (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR
       NEW.process_creation_filetime IS NULL OR
       NEW.process_creation_observed_at_ms IS NULL))
  OR (NEW.attempt_state = 'stopped' AND
      (NEW.creation_outcome IS NOT 'created' OR NEW.process_id IS NULL OR
       NEW.process_creation_filetime IS NULL OR NEW.wait_outcome IS NOT 'exited' OR
       NEW.exit_code IS NULL OR NEW.direct_exit_observed_at_ms IS NULL))
BEGIN
    SELECT RAISE(ABORT, 'attempt state requires its independent evidence');
END;

-- Legacy v1 numeric columns are copied without changing their storage class.
-- New values and changed values must use INTEGER; unchanged legacy values remain readable.
CREATE TRIGGER trg_execution_attempts_numeric_insert
BEFORE INSERT ON execution_attempts
WHEN typeof(NEW.attempt_number) != 'integer'
  OR (NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer')
  OR (NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer')
  OR (NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer')
  OR (NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer')
  OR (NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer')
BEGIN
    SELECT RAISE(ABORT, 'attempt numeric values must use INTEGER storage');
END;

CREATE TRIGGER trg_execution_attempts_numeric_update
BEFORE UPDATE ON execution_attempts
WHEN typeof(NEW.attempt_number) != 'integer'
  OR ((NEW.process_id IS NOT OLD.process_id OR typeof(NEW.process_id) != typeof(OLD.process_id))
      AND NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer')
  OR ((NEW.process_started_at_ms IS NOT OLD.process_started_at_ms OR typeof(NEW.process_started_at_ms) != typeof(OLD.process_started_at_ms))
      AND NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer')
  OR ((NEW.claimed_at_ms IS NOT OLD.claimed_at_ms OR typeof(NEW.claimed_at_ms) != typeof(OLD.claimed_at_ms))
      AND NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer')
  OR ((NEW.heartbeat_at_ms IS NOT OLD.heartbeat_at_ms OR typeof(NEW.heartbeat_at_ms) != typeof(OLD.heartbeat_at_ms))
      AND NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer')
  OR ((NEW.ended_at_ms IS NOT OLD.ended_at_ms OR typeof(NEW.ended_at_ms) != typeof(OLD.ended_at_ms))
      AND NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer')
  OR (
      (NEW.attempt_state IS NOT OLD.attempt_state OR
       NEW.creation_outcome IS NOT OLD.creation_outcome OR
       NEW.process_creation_filetime IS NOT OLD.process_creation_filetime OR
       NEW.process_creation_observed_at_ms IS NOT OLD.process_creation_observed_at_ms OR
       NEW.wait_outcome IS NOT OLD.wait_outcome OR
       NEW.exit_code IS NOT OLD.exit_code OR
       NEW.direct_exit_observed_at_ms IS NOT OLD.direct_exit_observed_at_ms)
      AND ( (NEW.process_id IS NOT NULL AND typeof(NEW.process_id) != 'integer')
         OR (NEW.process_started_at_ms IS NOT NULL AND typeof(NEW.process_started_at_ms) != 'integer')
         OR (NEW.claimed_at_ms IS NOT NULL AND typeof(NEW.claimed_at_ms) != 'integer')
         OR (NEW.heartbeat_at_ms IS NOT NULL AND typeof(NEW.heartbeat_at_ms) != 'integer')
         OR (NEW.ended_at_ms IS NOT NULL AND typeof(NEW.ended_at_ms) != 'integer'))
  )
BEGIN
    SELECT RAISE(ABORT, 'attempt numeric values must use INTEGER storage');
END;

-- Rebuild bundles to remove v1 experiment-only uniqueness. Legacy bundles remain
-- unassigned; attempt ownership is enforced for newly inserted rows after copy.
CREATE TABLE artifact_bundles_v2 (
    artifact_id TEXT PRIMARY KEY
        CHECK (typeof(artifact_id) = 'text' AND
               artifact_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    experiment_id TEXT NOT NULL
        CHECK (typeof(experiment_id) = 'text')
        REFERENCES experiments(experiment_id) ON DELETE RESTRICT,
    attempt_id TEXT COLLATE BINARY
        CHECK (attempt_id IS NULL OR typeof(attempt_id) = 'text'),
    relative_path TEXT NOT NULL UNIQUE
        CHECK (typeof(relative_path) = 'text' AND length(relative_path) > 0
               AND relative_path NOT GLOB '/*'
               AND relative_path NOT GLOB '*\\..*'),
    bundle_state TEXT NOT NULL
        CHECK (typeof(bundle_state) = 'text' AND
               bundle_state IN ('staging', 'validating', 'published', 'incomplete', 'unresolved')),
    bundle_manifest_sha256 TEXT
        CHECK (bundle_manifest_sha256 IS NULL OR
               (typeof(bundle_manifest_sha256) = 'text' AND
                length(bundle_manifest_sha256) = 64 AND
                bundle_manifest_sha256 NOT GLOB '*[^0-9a-f]*')),
    created_at_ms INTEGER NOT NULL
        CHECK (typeof(created_at_ms) = 'integer' AND created_at_ms >= 0),
    published_at_ms INTEGER
        CHECK (published_at_ms IS NULL OR
               (typeof(published_at_ms) = 'integer' AND published_at_ms >= 0)),
    CHECK (attempt_id IS NULL OR bundle_state != 'published' OR published_at_ms IS NOT NULL),
    UNIQUE (experiment_id, attempt_id),
    UNIQUE (experiment_id, artifact_id),
    FOREIGN KEY (experiment_id, attempt_id)
        REFERENCES execution_attempts(experiment_id, attempt_id) ON DELETE RESTRICT
);

INSERT INTO artifact_bundles_v2 (
    artifact_id, experiment_id, attempt_id, relative_path, bundle_state,
    bundle_manifest_sha256, created_at_ms, published_at_ms
)
SELECT
    artifact_id, experiment_id, NULL, relative_path, bundle_state,
    bundle_manifest_sha256, created_at_ms, published_at_ms
FROM artifact_bundles;

DROP TABLE artifact_bundles;
ALTER TABLE artifact_bundles_v2 RENAME TO artifact_bundles;

CREATE INDEX idx_artifact_bundles_state
    ON artifact_bundles(bundle_state, created_at_ms);
CREATE UNIQUE INDEX idx_artifact_bundles_experiment_artifact
    ON artifact_bundles(experiment_id, artifact_id);

-- Install after legacy copy so preserved NULL-attempt bundles remain valid.
CREATE TRIGGER trg_artifact_bundles_require_attempt_insert
BEFORE INSERT ON artifact_bundles
WHEN NEW.attempt_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'new artifact bundles require an execution attempt');
END;

CREATE TRIGGER trg_artifact_bundles_keep_attempt_update
BEFORE UPDATE OF attempt_id ON artifact_bundles
WHEN OLD.attempt_id IS NOT NULL AND NEW.attempt_id IS NULL
BEGIN
    SELECT RAISE(ABORT, 'attempt-owned artifact bundles cannot be unassigned');
END;

CREATE TRIGGER trg_artifact_bundles_publication_insert
BEFORE INSERT ON artifact_bundles
WHEN NEW.bundle_state = 'published' AND NEW.published_at_ms IS NULL
BEGIN
    SELECT RAISE(ABORT, 'published bundles require publication timestamp');
END;

-- Only an already-published, unassigned v1 row may retain a NULL timestamp.
-- Once downgraded or assigned, that legacy exception cannot be reused.
CREATE TRIGGER trg_artifact_bundles_publication_update
BEFORE UPDATE OF attempt_id, bundle_state, published_at_ms ON artifact_bundles
WHEN NEW.bundle_state = 'published' AND NEW.published_at_ms IS NULL
     AND NOT (OLD.attempt_id IS NULL AND OLD.bundle_state = 'published'
              AND OLD.published_at_ms IS NULL AND NEW.attempt_id IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'published bundles require publication timestamp');
END;

CREATE TABLE artifact_files (
    artifact_file_id TEXT PRIMARY KEY
        CHECK (typeof(artifact_file_id) = 'text' AND
               artifact_file_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    bundle_id TEXT NOT NULL
        CHECK (typeof(bundle_id) = 'text')
        REFERENCES artifact_bundles(artifact_id) ON DELETE RESTRICT,
    relative_path TEXT NOT NULL
        CHECK (typeof(relative_path) = 'text'
               AND length(relative_path) > 0
               AND relative_path NOT GLOB '/*'
               AND relative_path NOT GLOB '[A-Za-z]:*'
               AND instr(relative_path, char(92)) = 0
               AND relative_path NOT GLOB '*/'
               AND relative_path != '.'
               AND relative_path != '..'
               AND relative_path NOT GLOB './*'
               AND relative_path NOT GLOB '../*'
               AND relative_path NOT GLOB '*/./*'
               AND relative_path NOT GLOB '*/../*'
               AND relative_path NOT GLOB '*/.'
               AND relative_path NOT GLOB '*/..'),
    file_role TEXT NOT NULL
        CHECK (typeof(file_role) = 'text' AND
               file_role IN ('experiment_manifest', 'generation_jsonl', 'records_jsonl', 'status', 'paired_sidecar')),
    size_bytes INTEGER NOT NULL
        CHECK (typeof(size_bytes) = 'integer' AND size_bytes >= 0),
    digest_algorithm TEXT NOT NULL
        CHECK (typeof(digest_algorithm) = 'text' AND digest_algorithm = 'sha256'),
    digest_hex TEXT NOT NULL
        CHECK (typeof(digest_hex) = 'text' AND
               length(digest_hex) = 64 AND digest_hex NOT GLOB '*[^0-9a-f]*'),
    validation_state TEXT NOT NULL
        CHECK (typeof(validation_state) = 'text' AND
               validation_state IN ('pending', 'valid', 'invalid', 'unknown')),
    observed_at_ms INTEGER NOT NULL
        CHECK (typeof(observed_at_ms) = 'integer' AND observed_at_ms >= 0),
    UNIQUE (bundle_id, relative_path)
);

CREATE INDEX idx_artifact_files_bundle_path
    ON artifact_files(bundle_id, relative_path);

CREATE TABLE recovery_events (
    recovery_event_id TEXT PRIMARY KEY
        CHECK (typeof(recovery_event_id) = 'text' AND
               recovery_event_id GLOB '[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f]-4[0-9a-f][0-9a-f][0-9a-f]-[89ab][0-9a-f][0-9a-f][0-9a-f]-[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]'),
    experiment_id TEXT NOT NULL
        CHECK (typeof(experiment_id) = 'text')
        REFERENCES experiments(experiment_id) ON DELETE RESTRICT,
    attempt_id TEXT COLLATE BINARY
        CHECK (attempt_id IS NULL OR typeof(attempt_id) = 'text'),
    bundle_id TEXT COLLATE BINARY
        CHECK (bundle_id IS NULL OR typeof(bundle_id) = 'text'),
    previous_recovery_classification TEXT
        CHECK (previous_recovery_classification IS NULL OR
               (typeof(previous_recovery_classification) = 'text' AND
                length(previous_recovery_classification) BETWEEN 1 AND 128)),
    new_recovery_classification TEXT NOT NULL
        CHECK (typeof(new_recovery_classification) = 'text' AND
               length(new_recovery_classification) BETWEEN 1 AND 128),
    previous_belief_ref TEXT
        CHECK (previous_belief_ref IS NULL OR
               (typeof(previous_belief_ref) = 'text' AND
                length(previous_belief_ref) BETWEEN 1 AND 1024)),
    new_evidence_ref TEXT NOT NULL
        CHECK (typeof(new_evidence_ref) = 'text' AND
               length(new_evidence_ref) BETWEEN 1 AND 1024),
    corrected_entity TEXT NOT NULL
        CHECK (typeof(corrected_entity) = 'text' AND
               corrected_entity IN ('experiment', 'attempt', 'bundle', 'publication', 'process')),
    corrected_state TEXT
        CHECK (corrected_state IS NULL OR
               (typeof(corrected_state) = 'text' AND
                length(corrected_state) BETWEEN 1 AND 128)),
    subsystem_actor TEXT NOT NULL
        CHECK (typeof(subsystem_actor) = 'text' AND
               length(subsystem_actor) BETWEEN 1 AND 128),
    reason_code TEXT NOT NULL
        CHECK (typeof(reason_code) = 'text' AND length(reason_code) BETWEEN 1 AND 128),
    observed_at_ms INTEGER NOT NULL
        CHECK (typeof(observed_at_ms) = 'integer' AND observed_at_ms >= 0),
    FOREIGN KEY (experiment_id, attempt_id)
        REFERENCES execution_attempts(experiment_id, attempt_id) ON DELETE RESTRICT,
    FOREIGN KEY (experiment_id, bundle_id)
        REFERENCES artifact_bundles(experiment_id, artifact_id) ON DELETE RESTRICT
);

CREATE INDEX idx_recovery_events_experiment
    ON recovery_events(experiment_id, observed_at_ms);
CREATE INDEX idx_recovery_events_attempt
    ON recovery_events(attempt_id, observed_at_ms);
CREATE INDEX idx_recovery_events_bundle
    ON recovery_events(bundle_id, observed_at_ms);

CREATE TRIGGER prevent_recovery_event_duplicate_insert
BEFORE INSERT ON recovery_events
WHEN EXISTS (
    SELECT 1 FROM recovery_events
    WHERE recovery_event_id = NEW.recovery_event_id
)
BEGIN
    SELECT RAISE(ABORT, 'recovery event IDs cannot be replaced');
END;

CREATE TRIGGER prevent_recovery_event_update
BEFORE UPDATE ON recovery_events
BEGIN
    SELECT RAISE(ABORT, 'recovery events are append-only');
END;

CREATE TRIGGER prevent_recovery_event_delete
BEFORE DELETE ON recovery_events
BEGIN
    SELECT RAISE(ABORT, 'recovery events are append-only');
END;
