"""The benchmark grid: every cell run under two policies, saved and summarized.

A cell is one ScenarioSpec named by its beds per hospital, ambulances and
report window, for example ``b2_a3_w60``. Every cell is run under triage and
under first-come-first-served on the same seeds, and the difference in the
share of red casualties served is summarized per cell.

Run it, then read the saved file back::

    python -m ai_intelligence_lab.fairtriage.benchmark.grid run --out runs/g.jsonl
    python -m ai_intelligence_lab.fairtriage.benchmark.grid summarize runs/g.jsonl

The sizes are illustrative, not drawn from real incidents. Without a specialty
need greedy and optimal give identical results, so only greedy is run here.
"""

import argparse
import hashlib
import sys
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    DEFAULT_METRIC,
    GRID_METRIC_NAMES,
    finite_paired_differences,
    metric_by_name,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.benchmark.runner import (
    DEFAULT_HORIZON,
    Experiment,
    run_experiment,
)
from ai_intelligence_lab.fairtriage.benchmark.stats import (
    PairedSummary,
    paired_summary,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import (
    read_records,
    write_records,
)
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import (
    PairCoverage,
    pair_coverage,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    normalize_fixed_quotas,
)
from ai_intelligence_lab.fairtriage.transport.priority import fifo

CASUALTIES = 12
HOSPITALS = 3
BEDS = (1, 2, 3, 4)
AMBULANCES = (2, 3, 6)
WINDOWS = (0.0, 60.0, 240.0)

TRIAGE = "greedy"
FIRST_COME = "greedy_fifo"


def cell_name(beds: int, ambulances: int, window: float) -> str:
    return f"b{beds}_a{ambulances}_w{int(window)}"


def grid_specs(stay_minutes: float | None = None) -> dict[str, ScenarioSpec]:
    """Every cell of the grid, named, in a fixed order.

    ``stay_minutes`` goes to every spec. None keeps every hash as it was.
    """
    return {
        cell_name(beds, ambulances, window): ScenarioSpec(
            casualties=CASUALTIES,
            hospitals=HOSPITALS,
            beds_per_hospital=beds,
            ambulances=ambulances,
            report_window=window,
            stay_minutes=stay_minutes,
        )
        for beds in BEDS
        for ambulances in AMBULANCES
        for window in WINDOWS
    }


def grid_policies() -> dict[str, Policy]:
    return {
        TRIAGE: Policy(TRIAGE, greedy_allocate),
        FIRST_COME: Policy(FIRST_COME, greedy_allocate, priority=fifo),
    }


def run_grid(
    seeds: Iterable[int],
    *,
    stay_minutes: float | None = None,
    horizon: float = DEFAULT_HORIZON,
    fixed_quotas: Mapping[TriageCategory, int]
    | FixedQuotaConfig
    | Mapping[str, Mapping[TriageCategory, int] | FixedQuotaConfig]
    | None = None,
    selected_specs: Iterable[str] | None = None,
    selected_policies: Iterable[str] | None = None,
) -> tuple[RunRecord, ...]:
    """Run every cell under both policies on every seed."""
    specs = grid_specs(stay_minutes)
    if selected_specs is not None:
        selected = tuple(selected_specs)
        unknown = tuple(name for name in selected if name not in specs)
        if unknown:
            raise ValueError(f"unknown selected spec identity: {unknown[0]!r}")
        if len(set(selected)) != len(selected):
            raise ValueError("selected specs cannot contain duplicates")
        specs = {name: specs[name] for name in specs if name in set(selected)}
    if fixed_quotas is not None:
        if isinstance(fixed_quotas, Mapping):
            keys = tuple(fixed_quotas)
            if keys and all(isinstance(key, str) for key in keys):
                quotas_by_spec = cast(
                    Mapping[str, Mapping[TriageCategory, int] | FixedQuotaConfig],
                    fixed_quotas,
                )
                normalized_quotas = {
                    name: normalize_fixed_quotas(specs[name], quotas_by_spec[name])
                    for name in quotas_by_spec
                    if name in specs
                }
                unknown = tuple(name for name in quotas_by_spec if name not in specs)
                if unknown:
                    raise ValueError(
                        f"unknown fixed-quota spec identity: {unknown[0]!r}"
                    )
                missing = tuple(name for name in specs if name not in normalized_quotas)
                if missing:
                    raise ValueError(f"missing fixed quotas for spec {missing[0]!r}")
            else:
                category_quotas = cast(Mapping[TriageCategory, int], fixed_quotas)
                normalized_quotas = {
                    name: normalize_fixed_quotas(spec, category_quotas)
                    for name, spec in specs.items()
                }
        else:
            normalized_quotas = {
                name: normalize_fixed_quotas(spec, fixed_quotas)
                for name, spec in specs.items()
            }
    else:
        normalized_quotas = None
    policies = grid_policies()
    if selected_policies is not None:
        selected = tuple(selected_policies)
        unknown = tuple(name for name in selected if name not in policies)
        if unknown:
            raise ValueError(f"unknown base-grid policy: {unknown[0]!r}")
        if len(set(selected)) != len(selected):
            raise ValueError("selected policies cannot contain duplicates")
        policies = {name: policies[name] for name in policies if name in set(selected)}
    return run_experiment(
        Experiment(specs, tuple(seeds), policies),
        horizon=horizon,
        fixed_quotas=normalized_quotas,
    )


@dataclass(frozen=True, slots=True)
class CellSummary:
    cell: str
    summary: PairedSummary | None
    coverage: PairCoverage | None = None
    status: str = "available"


def summarize(
    records: Iterable[RunRecord],
    *,
    min_pairs: int = 100,
    metric: str = DEFAULT_METRIC,
    expected_seeds: Iterable[int] | None = None,
) -> tuple[CellSummary, ...]:
    """Per cell: triage minus first-come in ``metric`` (default: red served)."""
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs < 1:
        raise ValueError("min_pairs must be an integer of at least 1")
    kept = tuple(records)
    measure = metric_by_name(metric)
    planned = tuple(expected_seeds) if expected_seeds is not None else None
    rows: list[CellSummary] = []
    for name in grid_specs():
        coverage = pair_coverage(
            kept,
            name,
            TRIAGE,
            FIRST_COME,
            measure,
            expected_seeds=planned,
        )
        diffs = finite_paired_differences(kept, name, TRIAGE, FIRST_COME, measure)
        if diffs is None or len(diffs) == 0:
            rows.append(CellSummary(name, None, coverage, "unavailable"))
        elif len(diffs) < min_pairs:
            rows.append(CellSummary(name, None, coverage, "insufficient_pairs"))
        else:
            try:
                summary = paired_summary(diffs, min_pairs=min_pairs)
            except ValueError:
                rows.append(CellSummary(name, None, coverage, "unavailable"))
            else:
                rows.append(CellSummary(name, summary, coverage, "available"))
    return tuple(rows)


def format_table(rows: Iterable[CellSummary]) -> str:
    lines = ["cell | n mean low high share_pos share_neg"]
    for row in rows:
        if row.summary is None:
            coverage = row.coverage
            expected = (
                "unknown"
                if coverage is None or coverage.expected_pairs is None
                else str(coverage.expected_pairs)
            )
            valid = 0 if coverage is None else coverage.valid_metric_pairs
            lines.append(
                f"{row.cell} | {row.status} | expected {expected} valid {valid}"
            )
            continue
        s = row.summary
        lines.append(
            f"{row.cell} | {s.n} {s.mean:.3f} {s.low:.3f} {s.high:.3f} "
            f"{s.share_positive:.3f} {s.share_negative:.3f}"
        )
    return "\n".join(lines)


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _run(out: Path, seeds: int, stay_minutes: float | None) -> int:
    if seeds < 1:
        print("--seeds must be at least 1", file=sys.stderr)
        return 2
    try:
        grid_specs(stay_minutes)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 2
    if out.exists():
        print(f"{out} already exists; choose a new --out", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    records = run_grid(range(seeds), stay_minutes=stay_minutes)
    try:
        written = write_records(out, records)
    except FileExistsError:
        print(f"{out} already exists; choose a new --out", file=sys.stderr)
        return 1
    seconds = time.perf_counter() - start
    print(f"records: {written} seconds: {seconds:.1f}")
    print(f"sha256: {file_digest(out)}")
    return 0


def _summarize(
    path: Path,
    min_pairs: int,
    metric: str,
    expected_seeds: Iterable[int] | None,
) -> int:
    if expected_seeds is None:
        rows = summarize(
            read_records(path),
            min_pairs=min_pairs,
            metric=metric,
        )
    else:
        rows = summarize(
            read_records(path),
            min_pairs=min_pairs,
            metric=metric,
            expected_seeds=expected_seeds,
        )
    if metric != DEFAULT_METRIC:
        print(f"metric: {metric}")
    print(format_table(rows))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai_intelligence_lab.fairtriage.benchmark.grid",
        description="Run the triage grid, or summarize a saved run.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="run every cell and save the records")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--seeds", type=int, default=1000)
    run.add_argument("--stay-minutes", type=float, default=None)
    read = commands.add_parser("summarize", help="summarize a saved run")
    read.add_argument("path", type=Path)
    read.add_argument("--min-pairs", type=int, default=100)
    read.add_argument("--metric", choices=GRID_METRIC_NAMES, default=DEFAULT_METRIC)
    read.add_argument(
        "--seeds",
        type=int,
        default=None,
        help="planned seed count; omitted when the seed manifest is unknown",
    )
    args = parser.parse_args(argv)
    if args.command == "run":
        return _run(args.out, args.seeds, args.stay_minutes)
    if args.seeds is not None and args.seeds < 0:
        print("--seeds must be zero or greater", file=sys.stderr)
        return 2
    planned = range(args.seeds) if args.seeds is not None else None
    return _summarize(args.path, args.min_pairs, args.metric, planned)


if __name__ == "__main__":
    sys.exit(main())
