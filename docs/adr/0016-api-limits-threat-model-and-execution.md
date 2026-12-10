# 16. Limits, threat model and execution model for the API

Status: proposed

## Context

ADR 0015 chose the stack. It left open what the API accepts and how long a
request may run. The API has one route today (`GET /health`) and takes no
input. No route may accept a request body or a custom scenario until this
ADR is accepted.

`ScenarioSpec` checks minimums and some relations between sizes, but it has
no upper bounds. Run time grows with size. The measurements below were taken
after the route precompute (commit 6fb9815) and the exact-integer allocator
(commit 2ac0cdf), which changed the run time of the optimal policy. They are
the basis of the limits.

## Decision

### Threat model

The server runs on the planner's own machine. It has no accounts and no
authentication. What it protects: the machine's CPU and memory, the stored
experiments, and the correctness of the results. Out of scope: any other
address than 127.0.0.1, several users, remote deployment. Binding to another
address needs a new ADR.

1. A web page in the user's browser reaches the local server by DNS
   rebinding or a foreign `Host` header. An advisory for another project
   (GHSA-w48q-cv73-mx4w, MCP TypeScript SDK) describes this attack on a
   localhost server without authentication. Controls: bind 127.0.0.1;
   `TrustedHostMiddleware` with `allowed_hosts` 127.0.0.1 and localhost and
   `www_redirect=False` (its default is True); a test that a foreign `Host`
   gets 400.
2. A request that makes the server do too much work. OWASP API4:2023 lists
   the limits an API needs: execution time, memory, number of processes,
   payload size and number of array elements. Controls: the bounds below,
   a body limit, a time limit per run, one worker.
3. An oversized body. FastAPI leaves the body unlimited unless a limit is
   set. Control: `max_body_size` of 16 KiB on routes that take a body; the
   framework answers 413 when it is exceeded.
4. A cross-site POST. Controls: JSON only, no cookies, no forms, CORS not
   enabled.

### Bounds (Pydantic, in the API layer)

The API accepts the measured range and rejects the rest with 422. The core
is not changed.

| field | accepted |
|---|---|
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

The seed minimum is the bootstrap's `min_pairs`. The maximum matches the
seed range of ADR 0012. Both are decisions, not measurements. The existing
relations of `ScenarioSpec` still apply (for example hospitals below
junctions).

### Execution model

- Stored: `GET` routes that read stored experiments and presets. No
  computation, no request body. This is the first slice.
- Replay: one seed under one policy, only inside the small box (hospitals
  up to 10, beds up to 20, ambulances up to 20, junctions up to 100,
  extra_roads up to 100, casualties up to 100). Answered in the request.
- Job: everything else, including every comparison. One background worker
  runs the runs one after another and reports progress. A job can be
  cancelled.
- Every run, also a replay, starts in its own process and is killed at its
  time limit: 10 s inside the small box, 60 s outside it. A size cap cannot
  stop one slow run; this limit can.
- A run that hits its limit fails the job. A paired comparison with a seed
  missing under one policy is an error in `paired_values`, not a gap.
- Admission: a job is refused when its estimated time is over a budget.
  The estimate is runs times a cost per run. Cost per run, rounded up from
  the measurements: small box with 100 casualties or fewer, optimal 0.5 s,
  greedy 0.1 s; anything else, optimal 16 s, greedy 7 s. The budget is not
  set here. It is set when the worker exists, from a measurement of the
  worker itself.

## Consequences

- No comparison at 100 seeds fits in one request. From the totals below,
  100 seeds of optimal at 200 casualties take about 15 minutes per policy
  (INFERRED, the 30-seed total scaled up). That is why comparisons are jobs.
- The time limit is the guarantee, not the bounds. Factors do not act the
  same way at every size: `stay_minutes=10` made optimal slower at 200
  casualties on the base size and faster at the corner; specialty made it
  faster on the base size and slower at the corner (different seed sets).
  The cause of neither was tested.
- Process start is cheap: 0.216 to 0.239 s on this machine, so a process
  per run is not what limits throughput.
- The bootstrap is not a cost: 0.010 to 0.011 s per metric at 100 pairs.
- The cost table and the bounds hold for the commits named in Context. A
  change to the simulation or an allocator needs the measurements again.
- The measurement scripts live in `scratch/`, which git excludes, so a
  reader of the repository cannot re-run them. Moving them to a committed
  folder is a separate decision.
- A red-wait or served-fraction result on the small box can be exactly zero
  for both policies (see below). The screens must say "no difference found
  in these seeds" and not hide it.
- Exit condition: this ADR is accepted after the budget is set from the
  worker measurement and the open items below are measured or kept as
  rejected input.

## Acceptance

Measured on one Windows machine (Python 3.13.12), median and maximum of the
seconds per run, each run in a fresh process, 120 s timeout. The slowest
seed was run again three times.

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
so it was noise. The time limit of 60 s is about 3.8 times 15.6 s.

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
