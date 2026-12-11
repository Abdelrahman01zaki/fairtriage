# FairTriage — System Architecture

This document maps FairTriage's target six-layer architecture onto the current repository under `src/ai_intelligence_lab/`, distinguishing **Implemented**, **Partially Implemented**, and **Planned** components.

## 1. Architectural Principles & Dependency Rules

- **One-way dependencies:** Presentation/workbench layers consume outputs from evaluation and simulation; core simulation and optimization modules never import presentation or domain-specific UI code.
- **Domain-free reusable cores (enforced by tests):**
  - [allocation/](../src/ai_intelligence_lab/allocation/) and [simulation/](../src/ai_intelligence_lab/simulation/) must never import `ai_intelligence_lab.fairtriage` (verified by [tests/unit/test_architecture.py](../tests/unit/test_architecture.py)).
  - [fairtriage/benchmark/stats.py](../src/ai_intelligence_lab/fairtriage/benchmark/stats.py) imports only the Python standard library (verified by [tests/unit/test_stats_domain_free.py](../tests/unit/test_stats_domain_free.py)).
  - Benchmark coupling outside `stats.py` is explicitly accepted for now per [ADR 0005](adr/0005-benchmark-coupling-and-reuse.md).
- **Workbench isolation:** Nothing outside [workbench/](../src/ai_intelligence_lab/workbench/) imports it (verified by [tests/unit/test_workbench_isolation.py](../tests/unit/test_workbench_isolation.py)), and it adds no runtime dependency.
- **Package stability:** The distribution remains `ai-intelligence-lab` (`src/ai_intelligence_lab/`, Python `>=3.11`, zero runtime dependencies in [pyproject.toml](../pyproject.toml)) until Phase 6.

## 2. Target Layers Mapped to Current Repository

### Layer A — Scenario and Data Layer
*Responsibility:* Represent incidents, casualties, hospitals, ambulances, capabilities, road networks, and deterministic scenario generation.

- **Implemented:**
  - `src/ai_intelligence_lab/fairtriage/domain/`: `TriageCategory` (`triage.py`), `Casualty` with `needs` (`casualty.py`), `Hospital` with `beds` and `specialties` (`hospital.py`), `Ambulance` (`ambulance.py`), `Incident` (`incident.py`).
  - `src/ai_intelligence_lab/environments/road_network.py`: Immutable `Junction`, `Road`, and `RoadNetwork` (directed/two-way edges, straight-line `distance()`, and `without_road()`).
  - `src/ai_intelligence_lab/fairtriage/scenarios/generator.py`: Deterministic `ScenarioSpec` and `generate_scenario()` with independent `needs_rng` stream (`"burns"` specialty). `ScenarioSpec.stay_minutes` is optional (default `None`) and enters `spec_hash` only when set, so earlier hashes are unchanged ([ADR 0008](adr/0008-a-bed-can-become-free-again-after-a-stay.md), [ADR 0009](adr/0009-waiting-time-under-a-bed-stay.md)).
- **Planned (Phase 5):**
  - Severity-correlated `reported_at` distributions, multi-specialty configurations, multi-incident scenario representations, and dynamic disruption schedules.

### Layer B — Clinical and Decision Layer
*Responsibility:* Clinical observation models, triage classification rules, priority rules, clinical constraints, and harm models.

- **Implemented:**
  - `src/ai_intelligence_lab/fairtriage/triage/`: `Assessment` (`assessment.py`), adult START decision rules `StartRule` and `classify()` (`start.py`), and `TriageResult.explain()` via `triage_casualty()` (`engine.py`).
  - `src/ai_intelligence_lab/fairtriage/transport/priority.py`: Swappable `PriorityRule` (`by_urgency`, `fifo`).
- **Partially Implemented:**
  - `triage_casualty()` produces a `Casualty` with empty `needs` and is not yet wired into `Scenario` or `SimulationResult` explanations.
- **Planned (Phases 3–4):**
  - Time-dependent clinical harm / survival models, clinical safety bounds, triage reassessment, and resource-based priority rules.

### Layer C — Allocation and Dispatch Layer
*Responsibility:* Translate clinical/operational state into assignment problems, match casualties to ambulances and hospitals, route on road networks, and reposition idle units.

- **Implemented:**
  - `src/ai_intelligence_lab/allocation/`: Domain-free `Demand`, `Resource`, `AllocationProblem`, `Placement`, `Unplaced`, `Allocator` (`model.py`), `validate_allocation` (`validation.py`), `greedy_allocate` with `_why_not` reasons (`greedy.py`), and `optimal_allocate` using exact `Fraction` min-cost flow (`optimal.py`).
  - `src/ai_intelligence_lab/fairtriage/dispatch/`: A\* routing via shared `best_first` (`routing.py`) and nearest-available ambulance ranking `arrival_options` / `nearest_ambulance` (`dispatcher.py`).
  - `src/ai_intelligence_lab/fairtriage/transport/problem.py`: `build_transport_problem()` bridging `Incident`/`Hospital`/`RoadNetwork` to `AllocationProblem`.
  - `src/ai_intelligence_lab/fairtriage/simulation/repositioning.py`: `return_to_base`, `stay_at_hospital`, `adaptive`.
- **Known Limitations & Planned (Phases 2 & 4):**
  - `optimal_allocate` uses Bellman-Ford + `Fraction` (costly at scale) and ignores `Demand.arrived_at` in its objective.
  - `build_transport_problem()` omits simulation clock `now` and ambulance pickup travel time.
  - No fairness-aware or harm-aware allocator exists yet; a `Placement` carries no rationale of its own (the optional `DecisionStep` trace records what the allocator answered and the reason it gave for each unplaced casualty).

### Layer D — Simulation Layer
*Responsibility:* Deterministic discrete-event execution, immutable state transitions, dynamic events, and structured decision traces.

- **Implemented:**
  - `src/ai_intelligence_lab/simulation/event_queue.py`: Domain-free `EventQueue` with monotonic clock and FIFO tie-breaking.
  - `src/ai_intelligence_lab/fairtriage/simulation/`: `SimulationEvent` types (`events.py`), immutable `WorldState` and `AmbulanceStatus` (`state.py`), `Scenario`/`Transport`/`SimulationResult` (`scenario.py`), and `simulate()` (`engine.py`).
- **Known Limitations & Planned (Phases 2 & 5):**
  - `_Run._plan()` in `engine.py` solves the full `AllocationProblem` each step but consumes only the first placed casualty paired with `options[0]`.
  - `SimulationResult` keeps `transports`, `unserved`, `final_state` and `end_time`, plus a `trace` of `DecisionStep` records (one per dispatch, `simulation/trace.py`) only when `simulate(trace=True)` is used; there are no intermediate `WorldState` snapshots.
  - Single-incident only; `RoadNetwork.without_road()` is not yet triggered by dynamic simulation events; no loading/unloading durations. Bed turnover exists only as one optional `stay_minutes` for every casualty and hospital (default `None`, [ADR 0008](adr/0008-a-bed-can-become-free-again-after-a-stay.md)).

### Layer E — Research and Evaluation Layer
*Responsibility:* Fairness and outcome measurement, paired experiments, JSONL persistence, statistical intervals, and benchmark grids.

- **Implemented:**
  - `src/ai_intelligence_lab/fairtriage/fairness/metrics.py`: `gini()`, `CategoryFairness`, `FairnessReport`, `fairness_report()`, `waits_to_horizon()`, `HorizonWaits`, `horizon_fairness()`.
  - `src/ai_intelligence_lab/fairtriage/benchmark/`: `Policy` (`policy.py`), `RunRecord` & `spec_hash` (`records.py`), `run_once` & `run_experiment` (`runner.py`), JSONL `write_records` / `read_records` (`storage.py`), stdlib `paired_summary` bootstrap (`stats.py`), `paired_differences` (`comparison.py`), and CLI grids (`grid.py`, `grid_specialty.py`).
- **Known Limitations & Planned (Phases 1, 3, & 5):**
  - `CategoryFairness.gini` emits `None` for `< 2` transported casualties, matching `HorizonWaits.gini`; two or more transported observations preserve the calculated Gini value. Legacy JSONL rows containing `gini=0.0` with `< 2` transported observations remain readable, while `category_gini()` still returns `None` for `< 2`.
  - `CategoryFairness.served_fraction` returns `None` when `transported + unserved == 0` (undefined denominator), distinguishing absent classes from `0.0` (zero served out of non-zero casualties).
  - Numerical integrity (Phase 2C): integer-contract fields reject `bool` and `float`; metric, record, scenario, allocation, simulation, and routing contracts reject non-finite values; `gini()`, `paired_summary()`, `spread()`, and `RoadNetwork.distance()` rescale extreme finite inputs to avoid intermediate overflow, raising `OverflowError` when a true result exceeds finite `float` range; JSON/JSONL persistence enforces `allow_nan=False` and rejects `NaN`/`Infinity` tokens on read.
  - `benchmark/comparison.py` exposes `category_gini`, `category_horizon_gini`, and `finite_paired_differences()`, and `benchmark/uncertainty.py` reports pair coverage (`expected_pairs`, `complete_record_pairs`, `valid_metric_pairs`, and missing/invalid breakdowns).
  - `grid.py`, `grid_specialty.py`, and `grid_repositioning.py` summarize `red_served` by default, take `--metric`, `--stay-minutes` (where supported), and `--seeds`, and mark cells `"unavailable"` rather than silently dropping non-finite metrics or overflowed paired differences.

### Layer F — Analytical Workbench (Partially Implemented)
*Responsibility:* Interactive UI/CLI/API for scenario configuration, replayable simulation timelines, Pareto analysis, Lorenz curves, and counterfactual inspection.

- **Implemented** (`src/ai_intelligence_lab/workbench/`, standard library only):
  - `serialize.py`: pure functions that turn a scenario, a result and a decision trace into JSON-ready dicts.
  - `api.py`: a pure `route()` function. Routes: `/api/scenario`, `/api/simulate` and `/api/trace` (each by grid, cell, seed and policy, every value checked against a fixed list), and `/api/grid` (reads the saved summary).
  - `server.py`: `http.server` on `127.0.0.1`, `GET` only, serving one HTML page and the API with a `Content-Security-Policy` header.
  - `build_summary.py`: builds `data/grid_summary.json` from two saved grid runs and names each run by sha256.
  - `static/index.html`: the single page, with no build step and no external library.
- **Known Limitations & Planned:**
  - The API takes an optional `stay_minutes` from a fixed list (30, 60, 120 or 240); the page offers it as the Bed stay setting.
  - `pyproject.toml` declares `static/index.html` and `data/grid_summary.json` as package data and a test checks the declaration; a wheel built that way contained both (checked once by hand).
  - No route serves Pareto analysis, Lorenz curves or counterfactual inspection.
  - Other entry points: the benchmark CLIs (`grid.py`, `grid_specialty.py`) and the scripts in `examples/`.

## 3. Preserved Educational AI Lab Modules

The following modules predate FairTriage and remain preserved intact without restructuring:

- `src/ai_intelligence_lab/core/events.py` (`AlgorithmEvent`, `EventType`) — also used by `best_first` and `fairtriage/dispatch/routing.py`.
- `src/ai_intelligence_lab/algorithms/search/`: `SearchSpace` (`space.py`) and `best_first` (`best_first.py`) are reused by FairTriage routing; `bfs.py`, `dfs.py`, `ucs.py`, `greedy.py`, `astar.py`, `heuristics.py`, and `paths.py` support grid search labs.
- `src/ai_intelligence_lab/algorithms/csp/` (`problem.py`, `events.py`, `backtracking.py`) and `src/ai_intelligence_lab/environments/timetable.py` — finite-domain CSP lab with named constraints.
- `src/ai_intelligence_lab/algorithms/game_ai/__init__.py` — empty placeholder.
- `src/ai_intelligence_lab/environments/grid.py`, `environments/generators.py`, `evaluation/metrics.py`, `visualization/console.py`, and search examples in `examples/`.

## 4. Architecture Decision Records (`docs/adr/`)

Point-in-time technical decisions, measured benchmark limits, and pinned hashes live exclusively in `docs/adr/`:

- [ADR 0001](adr/0001-pin-dev-tools-defer-lockfile.md): Pin dev tools (`pytest`, `ruff`, `mypy`), defer lockfile.
- [ADR 0002](adr/0002-require-python-3-11.md): Require Python 3.11 or newer.
- [ADR 0003](adr/0003-benchmark-results-scope-and-limits.md): Scope and limits of the 1,000-seed benchmark results.
- [ADR 0004](adr/0004-what-reproducible-means-for-the-benchmark.md): Definition and SHA-256 measurements of benchmark reproducibility.
- [ADR 0005](adr/0005-benchmark-coupling-and-reuse.md): Accepted coupling inside `fairtriage/benchmark/` and `stats.py` isolation.
- [ADR 0006](adr/0006-pin-ubuntu-runners.md): Pin CI Ubuntu runners (`24.04` and `26.04`).
- [ADR 0007](adr/0007-full-hospitals-stay-in-the-problem.md): Full hospitals stay in the allocation problem with zero capacity.
- [ADR 0008](adr/0008-a-bed-can-become-free-again-after-a-stay.md): Optional bed stay, so a bed can become free again.
- [ADR 0009](adr/0009-waiting-time-under-a-bed-stay.md): Waiting time under a bed stay, measured grids, and clipping limits.
- [ADR 0010](adr/0010-the-local-workbench.md): The local workbench: standard library only, loopback, GET only, every value read from the engine or a saved summary.
