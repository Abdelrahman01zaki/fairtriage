# 16. Limits, threat model and execution model for the API

Status: accepted

This acceptance records the local research-MVP architecture and API contract
below. It does not activate request-body or job execution routes: numerical
request, process-tree memory, artifact-growth, timeout, and admission limits
remain pending controlled worker measurement and a documented follow-up
adoption decision.

## Context

ADR 0015 chose FastAPI/Pydantic for `apps/api`. Its implemented routes are
`GET /health` and the read-only `GET /evidence/{evidence_id}` projection; no
experiment-submission or execution route is enabled. B1 provides the canonical
`fairtriage.experiment` manifest, validation, runner, JSONL records, and artifact
bundle. The API must reuse
those research semantics rather than create a parallel experiment contract
or duplicate simulation and allocation logic. Local lifecycle metadata uses
the SQLite decision in [ADR 0019](0019-sqlite-local-experiment-lifecycle-store.md).

`ScenarioSpec` checks minimums and relations between sizes, but does not
provide general upper bounds. Run time, memory, and artifact size depend on
the workload. The historical profile below followed route precompute (commit
`6fb9815`) and the exact-integer allocator (commit `2ac0cdf`); those
measurements did not include the API worker described here.

## Decision

### API contract and manifest boundary

- Permit a bounded JSON submission using the existing B1
  `fairtriage.experiment` fields, except for the server-owned `output` field.
  This is a transport projection, not a second persisted manifest schema. The
  API transport model may enforce stricter transport and resource bounds, but
  `load_experiment_manifest()` remains the semantic validator for the complete
  internal manifest.
- The client supplies no `output` value or filesystem path. The server assigns
  an experiment ID, chooses a destination under its configured artifact root,
  injects that value, and constructs the complete B1 manifest before invoking
  the existing validator and runner.
- Accept only the existing manifest workflows, registered specifications,
  and registered policies. Reject custom scenarios until separately
  authorized. Reject unknown fields and do not accept executable code, Python
  imports, shell commands, plugins, or arbitrary configuration.
- Preserve the B1 runner, scenario generation, allocation, simulation,
  RunRecord, hashes, JSONL formats, and artifact semantics. Do not add a
  second experiment or artifact schema.
- Return opaque experiment/artifact identifiers, not local paths. Keep the
  service bound to loopback; network or multi-user deployment is out of scope.

### Threat model

The server runs on the planner's own machine. It has no accounts and no
authentication. What it protects: the machine's CPU and memory, the stored
experiments, and the correctness of the results. Out of scope: any other
address than 127.0.0.1, several users, remote deployment. Binding to another
address needs a new ADR. The application factory's Host validation does not
bind the listening socket. Until a launcher is approved, deployment must bind
explicitly to `127.0.0.1`; Host validation is an additional control, not a
substitute. A proxy rewriting an external request's Host to an allowed value
does not establish locality and is not approved. No network-accessible launch
configuration is approved.

1. A web page in the user's browser reaches the local server by DNS
   rebinding or a foreign `Host` header. An advisory for another project
   (GHSA-w48q-cv73-mx4w, MCP TypeScript SDK) describes this attack on a
   localhost server without authentication. Controls: bind 127.0.0.1;
   `TrustedHostMiddleware` with `allowed_hosts` 127.0.0.1 and localhost and
   `www_redirect=False` (its default is True); a test that a foreign `Host`
   gets 400.
2. A request that makes the server do too much work. OWASP API4:2023 lists
   the limits an API needs: execution time, memory, number of processes,
   payload size and number of array elements. Controls: measured API field and
   collection bounds, a strict body limit, per-run process limits, one worker,
   and admission control. Numerical limits remain pending measurement.
3. An oversized body. FastAPI leaves the body unlimited unless a limit is
   set. Enforce a strict limit before JSON parsing and return 413; the numeric
   ceiling remains pending controlled measurement and approval. The API
   accepts JSON only, without cookies, forms, or CORS.
4. A client-supplied path or executable configuration. The API does not accept
   filesystem locations, code, imports, shell commands, or plugin settings;
   the server owns all artifact destinations.

### Historical profile envelope (not active API limits)

The API must have strict field and collection bounds and reject invalid
requests with 422 before accepting a job. The following values were proposed
in the earlier draft as a profile envelope; **none is an active request or
worker limit under this acceptance**. They are retained for traceability only.
Adopting or changing any numeric value requires controlled worker measurement
and a documented follow-up decision. The core `ScenarioSpec` contract is not
changed by this ADR.

| field | previous proposal (inactive) |
|---|---|
| JSON request body | 16 KiB |
| casualties, greedy variants | 1 to 1000 |
| casualties, optimal variants | 1 to 200 |
| hospitals | 1 to 20 |
| beds_per_hospital | 5 to 50 |
| ambulances | 1 to 60 |
| junctions | 2 to 300 |
| extra_roads | 0 to 400 |
| report_window | 0 to 480 |
| stay_minutes | none, or 10 and above |
| special_hospitals | 0 to 10 |
| special_need_share | 0 to 0.6 |
| category_weights | the default only |
| seeds per comparison | 100 to 1000 |
| policies per job | 2 to 6 |

The seed minimum was tied to the bootstrap's `min_pairs`; the maximum was
tied to ADR 0012. These are policy choices, not measurements. Any API limits
must also apply the existing relations of `ScenarioSpec` (for example,
hospitals below junctions) and the existing B1 manifest validation.

The earlier draft also proposed per-run timeouts of 10 seconds inside the
small box and 60 seconds outside it, with estimated costs of 0.1/0.5 seconds
for small-box greedy/optimal runs and 7/16 seconds outside it. These values
are retained as historical proposals only; none is an active timeout, cost
model, or admission budget.

### Asynchronous experiment lifecycle

- When enabled, `POST /api/v1/experiments` accepts a bounded JSON B1 manifest
  submission, returns HTTP 202 with an accepted experiment identifier, and
  does not wait for the job to finish. Invalid submissions fail before a job
  is accepted or queued.
- `GET /api/v1/experiments` lists persisted experiments; `GET
  /api/v1/experiments/{id}` reports lifecycle state; `POST
  /api/v1/experiments/{id}/cancel` requests cancellation; `GET
  /api/v1/experiments/{id}/results` and `/artifacts` expose only results and
  artifacts belonging to that experiment. Responses never expose local
  filesystem paths.
- Artifact discovery returns opaque artifact IDs and types; callers never
  select a filename or path. Every field allowlist below defines a **future API
  response projection**. These allowlists do not describe current B1 serializer
  behavior or the raw on-disk artifacts: the current B1 serializers do not
  implement these API projections. In particular, raw `experiment.json`
  includes `output`, and raw `status.json` includes `invocation`; the proposed
  API projections deliberately exclude those fields. When implemented, API
  responses must be constructed from explicit positive allowlists, not by
  passing through raw artifact dictionaries. Unknown fields, including fields
  introduced by future schema versions, are excluded unless separately
  reviewed and explicitly approved. None of these projection protections is
  claimed to be implemented by the current B1 serializers.
- The future `experiment.json` API projection allows exactly these top-level
  keys: `schema` (literal `fairtriage.experiment`), `schema_version` (integer
  1), `workflow` (one of `base_grid`, `specialty_grid`, `repositioning_grid`),
  `selected_specs`, `seeds`, `policies`, `generation`, and `simulation`. It
  deliberately excludes `output`, which remains in the raw B1 artifact.
  `selected_specs` is an array of objects with exactly `name` (a validated,
  workflow-resolved spec identity) and `spec_hash` (SHA-256 hex string). Only
  spec identities and hashes validated against the registered workflow specs
  may be included. `seeds` is an array of strict non-negative integers.
  `policies` is an array of distinct registered policy IDs: base allows
  `greedy` and `greedy_fifo`; specialty additionally allows `optimal` and
  `optimal_fifo`; repositioning allows `greedy`, `greedy_stay`, and
  `greedy_adaptive`.
- Within the future `experiment.json` API projection, `generation` is an object
  with exactly `mode`, `global`, and `per_spec`. Experiment-manifest modes are
  `probabilistic` and `fixed`: `probabilistic` requires both quota values to be
  null; `fixed` requires exactly one quota value to be non-null. A non-null
  `global` is an object with exactly `RED`, `YELLOW`, `GREEN`, and `BLACK` keys,
  each a non-negative integer. A non-null `per_spec` is an object whose keys
  are exactly the selected spec names from the validated manifest and
  registered workflow specs; each value is the same exact four-category quota
  object. Never pass arbitrary `per_spec` map keys through. Existing B1
  validation enforces quota totals and other manifest semantics. Acceptance of
  some unknown input keys by the manifest loader does not authorize exposing
  them in API responses. `simulation` is an object with exactly `horizon`
  (finite positive number) and `stay_minutes` (null or finite positive
  number). Every unlisted key is excluded.
- The future `status.json` API projection allows exactly `status` (literal
  `complete`), `git_revision` (string), `python_version` (string), `platform`
  (string), and `record_count` (non-negative integer). It deliberately excludes
  `invocation`, which remains in the raw B1 artifact, as well as local paths,
  worker/process identity, tracebacks, and every unlisted key. The current
  producer uses the string `unavailable` if revision lookup fails; on success,
  it stores command output as a string without independently validating that it
  is a commit identifier. The projection makes no stronger validation promise.
- The future `records.jsonl` API projection allows exactly these top-level
  fields: `schema_version` (integer 1), `spec_name` (string), `spec_hash`
  (SHA-256 hex string), `seed` (strict non-negative integer), `policy_name`
  (registered policy ID), `served` and `unserved_total` (non-negative
  integers), `end_time` (finite non-negative number), `categories`,
  `horizon_waits`, and `horizon` (finite non-negative number). `categories` is
  an array of objects allowing exactly `category` (START category name),
  `transported` and `unserved` (non-negative integers), `mean_wait`,
  `median_wait`, `worst_wait`, `mean_to_hospital`, and `worst_to_hospital`
  (finite non-negative numbers or null), and `gini` (null or a finite value in
  [0, 1]). `horizon_waits` is an array of objects allowing exactly `category`
  (START category name), `count` (non-negative integer), `mean_wait` (finite
  non-negative number), and `gini` (null or a finite value in [0, 1]).
- The future `generation.jsonl` API projection allows exactly these top-level
  fields: `schema` (literal `fairtriage.generation-manifest`),
  `schema_version` (integer 1), `spec_name` (string), `spec_hash` (SHA-256 hex
  string), `seed` (strict non-negative integer), and `generation`. The nested
  `generation` object allows exactly `mode`, `quotas`, `random_streams`, and
  `generator`. Generation-JSONL modes are `fixed_quota` and `probabilistic`
  (distinct from the experiment-manifest modes `fixed` and `probabilistic`).
  `fixed_quota` requires `quotas` to be an object with exactly `RED`, `YELLOW`,
  `GREEN`, and `BLACK` keys and non-negative integer values; `probabilistic`
  requires null `quotas`. For fixed mode, `random_streams` allows exactly the
  string fields `category`, `details`, and `needs`, with values
  `f"{seed}:fixed-quota-categories"`, `f"{seed}:fixed-quota-details"`, and
  `f"{seed}:needs"`, respectively. For probabilistic mode it allows exactly
  the string fields `main` and `needs`, with values `str(seed)` and
  `f"{seed}:needs"`. `details` is a scalar string, not a nested object.
  `generator` is the fixed B1 identifier
  `ai_intelligence_lab.fairtriage.scenarios.generator`, not a filesystem path
  or executable configuration.
- Do not expose paired-run sidecars through the API yet. Their B1 fields include
  callback/allocator references and configuration, runtime and travel
  observations, and source/runtime provenance. Any sidecar API projection
  requires a separate source audit and explicit reviewed field-level allowlist.
- Raw B1 files remain unchanged at rest; the projections above are API-only
  views, not a new persisted scientific artifact schema. Every lookup is scoped
  to the requested experiment and checked against the configured artifact root
  at access time, with symlink escapes rejected.
- Errors use one machine-readable envelope:
  `{"error":{"code":"...","message":"..."}}`. Initial mappings are
  `400 invalid_host`, `413 request_too_large`, `422 invalid_manifest` or
  `invalid_request`, `404 route_not_found`, `unknown_experiment`, or
  `unknown_artifact`, `405 method_not_allowed`, `409 invalid_transition`,
  `429 capacity_rejected`, and `503 worker_unavailable`. A framework HTTP error
  without a specific mapping uses `http_error` with its original status and a
  generic safe message. Use 429 when the service is healthy but the request
  exceeds current admission capacity; use 503 when the worker service is
  unavailable or shutting down. Messages are safe for clients and never include
  tracebacks, local paths, request values, or internal exception details. The
  OpenAPI contract and tests must preserve these codes and status categories;
  field-level details may be added without changing the envelope.
- Lifecycle values are `queued`, `running`, `cancel_requested`, `completed`,
  `failed`, `cancelled`, `timed_out`, and `interrupted`. A queued job may be
  cancelled immediately. A running job remains `cancel_requested` until its
  child process has actually terminated; only then may it become `cancelled`.
  Cancellation is best-effort, not an immediate guarantee.
- A job becomes `completed` only after all requested runs and the existing B1
  artifact bundle have completed successfully. Failed, timed-out, cancelled,
  or interrupted jobs are never reported as completed and do not publish a
  misleading completion marker.

### Worker and admission model

- One serial worker/coordinator serves the initial local MVP. It accepts work
  only when capacity is available and reports progress after completed runs.
  Long-running simulations do not execute in an HTTP request handler.
- Each accepted experiment executes in an isolated subprocess. Each individual
  manifest run also remains isolated in a child process so it can be bounded
  and terminated independently. Process-tree termination must be verified
  before cancellation or timeout is reported as complete.
- A worker crash or restart must not silently rerun work. Queued work remains
  eligible for dispatch; a previously running job whose process ownership and
  result cannot be proven is marked `interrupted`. A job is reconciled as
  completed only after its B1 completion marker and artifact contents are
  verified.
- Admission estimates total work from the validated manifest and measured
  per-run worker cost. Requests over the approved budget or unavailable worker
  capacity are rejected. Queue depth, request size, per-field/collection
  bounds, CPU, wall-clock timeout, process-tree memory, disk growth, and total
  admission budget remain unset until controlled worker measurements and a
  documented follow-up decision.
- The API does not expose a custom-scenario route. Any future custom scenario
  capability requires explicit ADR authorization and its own validated
  request contract.

## Consequences

- Experiment submissions are asynchronous jobs; an HTTP request does not wait
  for a research comparison to finish. The earlier estimate that 100 optimal
  seeds at 200 casualties could take about 15 minutes per policy remains a
  historical inference from a 30-seed total, not a current worker budget.
- Historical runs varied by setting: `stay_minutes=10` made optimal slower at
  200 casualties on the base size and faster at the corner; specialty changed
  the direction across sizes and seed sets. Neither cause was established.
- Process startup measured in the historical profile was 0.216–0.239 seconds.
  This is not a measurement of the approved API worker or its process tree.
- The historical bootstrap calculation took 0.010–0.011 seconds per metric
  at 100 pairs. It does not bound job execution or artifact storage.
- The historical cost table and profile envelope describe the commits named in
  Context only. Changes to the simulation or allocator require remeasurement;
  worker overhead, cancellation, process-tree memory, and artifact growth have
  not been measured here.
- The old measurement scripts live in ignored `scratch/` and are not
  reproducible from the repository. Moving measurement tooling into a tracked
  location is a separate decision.
- Results may show no difference in the measured seeds. Reports must say so
  rather than imply an effect.
- Follow-up gate: before enabling request-body or execution routes to accept
  work, measure the worker and adopt explicit request, process-tree memory,
  disk, timeout, queue/admission, and recovery limits in a documented decision.
  Until then, those endpoints must remain disabled or reject submissions; this
  ADR does not establish active numeric limits.

## Historical engine measurements (not worker acceptance)

These observations were recorded on one Windows machine with Python 3.13.12.
They describe historical engine workloads run in fresh processes with a 120 s
measurement timeout; they are not current worker measurements, validated
resource budgets, or active API limits. Peak memory was printed as 3.6 MB, but
the method does not establish a process-tree RSS bound. ADR 0004 records
historical JSONL output sizes; those do not include API staging, per-run
intermediate storage, SQLite, backups, or queued jobs and are not an artifact
disk budget.
The slowest historical seed was run again three times.

Corner (hospitals 20, beds 50, ambulances 60, junctions 300, extra_roads
400), 30 seeds:

| policy and case | median | max |
|---|---|---|
| optimal, 100 casualties, window 0 | 2.02 | 2.60 |
| greedy, 500, window 0 | 2.10 | 2.33 |
| greedy, 1000, window 0 | 5.19 | 5.49 |
| greedy, 1000, window 0, stay 10 | 5.69 | 6.16 |
| optimal, 200, window 0 | 9.30 | 9.58 |
| optimal, 200, window 0, stay 10 | 9.46 | 9.68 |
| optimal, 200, stay 10 | 3.85 | 4.11 |

One maximum of 3.72 (optimal, 100, window 0, stay 10) ran again at 1.75 to
1.84, so it was noise. Peak memory printed 3.6 MB in every case.

Other policies and settings at the corner, window 0, 10 seeds:

| policy and case | median | max |
|---|---|---|
| greedy_fifo, 1000 | 5.27 | 5.66 |
| greedy_stay, 1000 | 4.94 | 5.13 |
| greedy_adaptive, 1000 | 4.93 | 5.21 |
| optimal_fifo, 200 | 9.23 | 9.79 |
| optimal, 200, 5 beds per hospital | 4.03 | 4.43 |
| optimal, 200, 10 beds per hospital | 7.70 | 7.90 |
| greedy, 1000, specialty (4 hospitals, share 0.3) | 5.98 | 6.49 |
| optimal, 200, specialty (4 hospitals, share 0.3) | 10.36 | 14.06 |

Optimal at 200 with specialty, 10 seeds, window 0, by setting:

| special hospitals, share | median | max (again) |
|---|---|---|
| 1, 0.3 | 11.12 | 11.54 (11.50 to 11.80) |
| 4, 0.1 | 10.00 | 15.60 (15.49 to 15.56) |
| 4, 0.6 | 10.35 | 15.86 (9.91 to 9.94) |
| 10, 0.3 | 8.91 | 12.77 (12.74 to 12.82) |

The slowest repeatable run was 15.6 s. The 15.86 above ran again at 9.9 s,
so it was noise. The earlier draft compared its unapproved 60 s timeout
proposal with this observation; that comparison is historical, not a current
safety guarantee.

Small box (hospitals 10, beds 20, ambulances 20, junctions 100, extra_roads
100, window 20), 100 seeds in one process, total seconds for 100 runs:

| casualties | greedy | optimal |
|---|---|---|
| 50 | 4.6 | 6.7 |
| 100 | 7.4 | 35.9 |

On that box `red_served` had a mean difference printed as 0.000 with an
interval printed as [0.000, 0.000] at both sizes. This suggests the two
policies served the same share of RED casualties in all or nearly all
seeds (INFERRED: the shares of positive and negative differences were not
printed). This is a timing result, not a comparison of the policies.

Process start with the core imported: 0.239, 0.216 and 0.239 s.

Not checked: sizes inside the small box other than 50 and 100 casualties on
its upper edge, another machine, Python 3.11, `category_weights` other than
the default, `extra_roads` above 400, `stay_minutes` below 10,
`beds_per_hospital` below 5, `report_window` above 480 at the corner, greedy
at 100 and 200 casualties at the corner, more than 10 seeds for the policies
of the second table, the cost of a worker with progress and cancel, memory
at sizes other than the corner, whether `allowed_hosts` matches a `Host`
header that carries a port, and how FastAPI treats a JSON body sent with
another content type. The causes of the slow seeds (seed 2 was the slowest
in 7 of 12 corner cases) and of the opposite effects above were not tested.
