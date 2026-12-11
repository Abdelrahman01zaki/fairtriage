# 18. Numerical integrity, strict contracts, and undefined ratios

Status: accepted

## Context

A Phase 2C numerical integrity audit identified silent numerical failures across metrics, records, JSON/JSONL persistence, summary statistics, undefined class denominators, integer-contract validation, and road-network routing:

1. `gini([0.0, 1e308])` overflowed intermediate sums (`inf / inf -> NaN`) and returned `0.0` instead of `0.5` via `max(0.0, NaN)`.
2. `RunRecord`, `CategoryFairness`, and `HorizonWaits` lacked full type/finiteness validation, while `json.dumps` / `json.loads` permitted non-standard `NaN` and `Infinity` tokens.
3. Summary arithmetic (`statistics.fmean`, `sum(...)`, `statistics.quantiles`, `total_horizon_wait`, and paired subtraction) could overflow on extreme finite inputs or silently drop overflowed grid differences.
4. `CategoryFairness.served_fraction` and `triage_error_run._error_shares` returned `0.0` when the class denominator was zero.
5. Integer-contract fields accepted `bool` and `float` values via numeric inequality checks.
6. Derived road-network distances, fastest-speed estimates, A* heuristics, and accumulated step costs could overflow or produce `NaN`.

## Decision

1. **Four-state semantic separation:** FairTriage distinguishes **missing** (`None` for absent records/metrics), **undefined** (`None` for zero-denominator ratios such as `CategoryFairness.served_fraction` when `transported + unserved == 0` and absent class shares in `triage_error_run`), **invalid** (non-finite, boolean-as-number, or out-of-contract values, rejected on construction and JSON/JSONL I/O), and **measured zero** (`0.0`).
2. **Historical JSONL compatibility without schema bump:** `SCHEMA_VERSION` remains `1`. Historical records with omitted `horizon`/`horizon_waits`/`*_to_hospital` fields or legacy `gini=0.0` when `transported < 2` remain readable, while new `fairness_report` runs emit `None` for `< 2` observations and `category_gini()` continues returning `None` when `transported < 2`.
3. **Strict JSON & contract validation:** Integer-contract fields reject `bool` and `float`; float-contract fields reject `bool` and non-finite values (`NaN`, `±inf`). JSON serializers enforce `allow_nan=False`, and JSON/JSONL readers reject `NaN`/`Infinity`/`-Infinity` tokens with 1-based line diagnostics in `read_records`.
4. **Overflow policy:**
   - Rescale before aggregating when the final result is mathematically representable (`gini`, `paired_summary`, `spread`, and `RoadNetwork.distance`).
   - Raise `OverflowError` when a true derived quantity exceeds finite `float` range (`total_horizon_wait`, `paired_differences`, `RoadNetwork.distance`, `_fastest_speed`, routing heuristic `estimate`, and `best_first` cost/f-score accumulation).
   - In grid `summarize()` calls, cells with non-finite metric values or overflowed paired differences become `status="unavailable"` (`summary=None`) rather than silently dropping pairs.

## Consequences

- Existing valid benchmark records and Phase 1 / Phase 2A / Phase 2B semantics remain intact.
- Editing `comparison.py`, `stats.py`, `grid.py`, and `grid_specialty.py` intentionally invalidates any pre-built ADR 0017 comparison-table artifact until rebuilt by the user's protected builder workflow.
