# 19. SQLite for local experiment lifecycle metadata

Status: accepted

## Context

ADR 0011 keeps dependency-using application code under `apps/` and leaves the
core package free of runtime dependencies. ADR 0015 selected FastAPI and left
the database undecided. ADR 0016 defines the approved local experiment API
and worker direction. The product roadmap calls for a local experiment store
and background benchmark jobs.

B1 already defines the scientific record: a validated `fairtriage.experiment`
manifest is executed by the existing research engine and produces the existing
JSONL/artifact bundle. The application needs durable experiment identity and
lifecycle state, but it must not copy or reinterpret the simulation results as
a second scientific store.

## Decision

### Database and ownership

- Use Python's standard-library `sqlite3` from `apps/api` for local lifecycle
  metadata. Do not add a database runtime dependency to `ai_intelligence_lab`.
- Keep the database in the API's configured local application-state directory,
  separate from the configured artifact root. Neither location is supplied by
  an API client.
- SQLite is for the initial single-user, loopback-only MVP. One worker
  coordinator serializes writes; API readers use short-lived connections and
  transactions.
- Do not use PostgreSQL, an ORM, Alembic, or an external queue in this MVP.
  There is no measured concurrent-user or distributed-worker requirement to
  justify their operational cost.

### Persisted data

Persist one lifecycle row per accepted experiment, including:

- stable experiment ID and lifecycle status;
- canonical complete B1 manifest and its digest;
- created, updated, started, and finished timestamps;
- current run index/progress;
- cancellation and timeout timestamps/state;
- a safe error code and summary;
- an opaque, server-owned artifact reference; and
- worker-attempt/process identity needed for truthful recovery.

Do not duplicate `RunRecord` rows, fairness metrics, allocation results, or
scenario-generation logic into SQLite. The existing B1 manifest, JSONL records,
generation provenance, sidecars, and artifact bundle remain the scientific
source of truth and retain their schemas and overwrite behavior.

### Schema versioning and migrations

- Set and inspect `PRAGMA user_version` on database open.
- Store ordered SQL migrations under `apps/api`; apply each migration in a
  transaction and advance `user_version` only when that migration commits.
- Fail startup clearly on a database version newer than the application
  understands. Never silently recreate, truncate, or downgrade the database.
- Migration code and tests belong to the API application; no migration logic
  belongs in the research core.

### Transactions and write serialization

- Persist a validated accepted job as `queued` before making it visible to the
  worker. A failed insert means the job was not accepted.
- Claim jobs with a conditional state update so duplicate dispatch cannot
  start the same accepted job twice.
- Commit lifecycle/progress changes in short transactions. Serialize all
  worker writes through the single coordinator; do not allow independent API
  worker processes to write job state concurrently.
- Configure a finite SQLite busy timeout. Its numeric value is an
  implementation/profile setting and is not specified by this ADR.
- Publish the existing artifact bundle through its existing staging/finalize
  behavior, then commit `completed`. Because SQLite and the filesystem cannot
  share one atomic transaction, startup reconciliation must verify the B1
  completion marker, manifest identity, and artifact contents before resolving
  a database/artifact mismatch.

### Restart and interrupted-job recovery

- Requeue persisted `queued` jobs after startup reconciliation.
- A previously `running` or `cancel_requested` job may be resumed only if the
  worker can prove ownership of the same live child and safely reattach. If
  ownership or outcome cannot be proven, mark it `interrupted`; do not silently
  rerun it or mark it `completed`.
- Reconcile an already-published artifact as `completed` only after validating
  its server-owned experiment identity and complete B1 artifact contents. If
  staging or incomplete output remains, do not report success. Cleanup may
  remove only staging owned by that experiment after its worker is confirmed
  stopped; never delete historical completed artifacts as recovery.
- A cancelled or timed-out job is terminal only after the child process has
  actually terminated. The API must distinguish a pending cancellation request
  from confirmed `cancelled` state.

### Backup and recovery

- Use a coordinator-controlled quiesced boundary for a backup. Stop accepting
  new jobs and pause worker claims while keeping read-only API access available.
  Let active child runs terminate and finish or fail artifact finalization and
  the corresponding database state transaction. Persisted queued jobs remain
  queued. If the boundary cannot be reached safely, abort the backup attempt
  and resume normal operation without creating a valid-backup marker.
- While admissions, claims, and lifecycle writes are quiesced, create an online
  database snapshot with `sqlite3.Connection.backup()`. Do not copy an open
  database file as a normal file operation.
- Copy every finalized bundle in the artifact root, including unreferenced
  bundles, into the backup set. Create a versioned inventory containing an
  opaque backup ID, the database snapshot digest, experiment/artifact
  references, each B1 manifest digest, and relative file names and digests.
  Mark extra unreferenced bundles as orphans; preserve them without associating
  them with an experiment or deleting them. Record staging/incomplete bundles
  as incomplete and never classify them as completed artifacts.
- Verify that every artifact referenced by a completed database row exists in
  the copy and matches its manifest and file digests. A missing or incomplete
  referenced bundle, or any identity/digest mismatch, makes the backup set
  incomplete. Write the backup-set manifest/valid marker only after verifying
  the database snapshot and inventory together. A partial copy or failed
  verification must not be presented as a complete backup.
- Resume normal admission and dispatch only after the backup set has been
  verified or the attempt has been marked incomplete. The quiesced boundary
  reduces snapshot skew but does not make SQLite and filesystem operations
  atomic.
- Restore only a database snapshot and artifact inventory bound by the same
  backup-set manifest and backup ID. Validate database references, B1
  manifests, completion markers, and file digests before serving results.
  Report missing references and incomplete bundles as incomplete/failed; report
  extra unreferenced bundles as orphans; report manifest or digest mismatches
  as integrity failures. Never synthesize artifacts from metadata or silently
  treat an inconsistent restore as successful.
- Retention/deletion policy for completed research artifacts is not decided
  here. The MVP does not automatically delete them.

### Reconsideration

Revisit SQLite in a separate ADR if measured local write contention, sustained
storage/retention needs, availability requirements, multi-user access, or
multi-machine workers exceed this model. PostgreSQL, tenant isolation, and an
external queue require a new threat model and explicit approval; they are not
a consequence of this decision.

## Consequences

- Lifecycle and recovery metadata can be queried without reading entire JSONL
  bundles, while the established B1 artifacts remain unchanged and auditable.
- The single-writer model is intentionally simple and limits throughput to the
  approved local worker. It is not a multi-user or network-service design.
- Cross-resource recovery must be tested because the filesystem bundle and
  SQLite transaction do not commit atomically.
- No application code, database file, migration, or dependency is introduced
  by this ADR itself.
