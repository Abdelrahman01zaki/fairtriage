"""Build the small summary file the workbench grid view reads.

It re-uses the ``summarize`` functions of the two benchmark grids. The only
number it adds is, per cell, the mean change in casualties served per category,
read from the saved records. The result names the saved run it came from by sha256,
so every number on the page can be traced to a file.

    python -m ai_intelligence_lab.workbench.build_summary \
        --plain runs/grid3.jsonl --specialty runs/spec1000.jsonl --out summary.json
"""

import argparse
import json
import math
import statistics
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.comparison import Metric
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.benchmark.stats import PairedSummary
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import PairCoverage
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

NOTE = (
    "Illustrative simulated data, not a real incident. n counts the seeds where "
    "the metric is defined for both policies, so it can be below the seed count."
)
METRIC = "share of red casualties served, first policy minus second policy"
SHIFT_METRIC = (
    "mean change in casualties served per category over every seed, first policy "
    "minus second policy; it sums to 0 when both serve the same number in total"
)


def _coverage(coverage: PairCoverage | None) -> dict[str, Any]:
    if coverage is None:
        return {"available": False}
    return {
        "expected_pairs": coverage.expected_pairs,
        "complete_record_pairs": coverage.complete_record_pairs,
        "valid_metric_pairs": coverage.valid_metric_pairs,
        "record_pair_coverage": coverage.record_pair_coverage,
        "valid_pair_coverage": coverage.valid_pair_coverage,
        "metric_validity_given_complete_records": (
            coverage.metric_validity_given_complete_records
        ),
    }


def _cell(
    name: str,
    spec: ScenarioSpec,
    summary: PairedSummary | None,
    shift: dict[str, Any],
    *,
    status: str,
    coverage: PairCoverage | None,
) -> dict[str, Any]:
    identity = {
        "cell": name,
        "beds": spec.beds_per_hospital,
        "ambulances": spec.ambulances,
        "window": spec.report_window,
    }
    if summary is None:
        return {
            **identity,
            "status": status,
            "coverage": _coverage(coverage),
            **shift,
        }
    return {
        **identity,
        "n": summary.n,
        "mean": summary.mean,
        "low": summary.low,
        "high": summary.high,
        "share_positive": summary.share_positive,
        "share_negative": summary.share_negative,
        **shift,
    }


def _by_cell(records: Sequence[RunRecord]) -> dict[str, list[RunRecord]]:
    grouped: dict[str, list[RunRecord]] = defaultdict(list)
    for record in records:
        grouped[record.spec_name].append(record)
    return grouped


def _served(category: TriageCategory) -> Metric:
    def count(record: RunRecord) -> float | None:
        rows = tuple(c for c in record.categories if c.category is category)
        if not rows:
            return None
        return float(sum(c.transported for c in rows))

    return count


def _shift(
    records: Sequence[RunRecord], cell: str, first: str, second: str
) -> dict[str, Any]:
    """Mean change in casualties served per category, first policy minus second."""
    by_seed: dict[int, dict[str, RunRecord]] = {}
    for record in records:
        if record.spec_name != cell:
            continue
        if record.policy_name not in (first, second):
            continue
        slot = by_seed.setdefault(record.seed, {})
        if record.policy_name in slot:
            raise ValueError(
                f"seed {record.seed} has two records for policy {record.policy_name!r}"
            )
        slot[record.policy_name] = record

    for seed, slot in by_seed.items():
        if first not in slot or second not in slot:
            raise ValueError(f"seed {seed} in cell {cell} has a missing policy record")
        if slot[first].spec_hash != slot[second].spec_hash:
            raise ValueError(f"seed {seed} was run on different specs")

    shift: dict[str, float | None] = {}
    shift_n: dict[str, int] = {}
    for category in TriageCategory:
        measure = _served(category)
        finite_diffs: list[float] = []
        for slot in by_seed.values():
            if first not in slot or second not in slot:
                continue
            first_value = measure(slot[first])
            second_value = measure(slot[second])
            if first_value is None or second_value is None:
                continue
            difference = first_value - second_value
            if math.isfinite(difference):
                finite_diffs.append(difference)
        if finite_diffs:
            shift[category.name] = statistics.fmean(finite_diffs)
            shift_n[category.name] = len(finite_diffs)
        else:
            shift[category.name] = None
            shift_n[category.name] = 0
    return {"served_shift": shift, "served_shift_n": shift_n}


def _source(path: Path, records: Sequence[RunRecord]) -> dict[str, Any]:
    return {
        "file": path.name,
        "sha256": grid.file_digest(path),
        "records": len(records),
        "seeds": len({record.seed for record in records}),
    }


def _plain_block(path: Path, min_pairs: int) -> dict[str, Any]:
    records = read_records(path)
    specs = grid.grid_specs()
    rows = grid.summarize(records, min_pairs=min_pairs)
    grouped = _by_cell(records)
    cells: list[dict[str, Any]] = []
    for r in rows:
        shift = _shift(grouped[r.cell], r.cell, grid.TRIAGE, grid.FIRST_COME)
        cells.append(
            _cell(
                r.cell,
                specs[r.cell],
                r.summary,
                shift,
                status=r.status,
                coverage=r.coverage,
            )
        )
    return {
        "source": _source(path, records),
        "comparisons": [
            {
                "first": grid.TRIAGE,
                "second": grid.FIRST_COME,
                "cells": cells,
            }
        ],
    }


def _specialty_block(path: Path, min_pairs: int) -> dict[str, Any]:
    records = read_records(path)
    specs = grid_specialty.grid_specs()
    rows = grid_specialty.summarize(records, min_pairs=min_pairs)
    grouped = _by_cell(records)
    return {
        "source": _source(path, records),
        "comparisons": [
            {
                "first": first,
                "second": second,
                "cells": [
                    _cell(
                        r.cell,
                        specs[r.cell],
                        r.summary,
                        _shift(grouped[r.cell], r.cell, first, second),
                        status=r.status,
                        coverage=r.coverage,
                    )
                    for r in rows
                    if r.first == first and r.second == second
                ],
            }
            for first, second in grid_specialty.COMPARISONS
        ],
    }


def build_summary(
    plain: Path, specialty: Path, *, min_pairs: int = 100
) -> dict[str, Any]:
    """The summary of the plain grid and the specialty grid as a plain dict."""
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs < 1:
        raise ValueError("min_pairs must be an integer of at least 1")
    return {
        "note": NOTE,
        "metric": METRIC,
        "shift_metric": SHIFT_METRIC,
        "min_pairs": min_pairs,
        "grids": {
            "plain": _plain_block(plain, min_pairs),
            "specialty": _specialty_block(specialty, min_pairs),
        },
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai_intelligence_lab.workbench.build_summary",
        description="Summarize two saved grid runs into one small JSON file.",
    )
    parser.add_argument("--plain", type=Path, required=True)
    parser.add_argument("--specialty", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--min-pairs", type=int, default=100)
    args = parser.parse_args(argv)
    if args.out.exists():
        print(f"{args.out} already exists; choose a new --out", file=sys.stderr)
        return 1
    summary = build_summary(args.plain, args.specialty, min_pairs=args.min_pairs)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(summary, indent=2, sort_keys=True, allow_nan=False) + "\n"
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"sha256: {grid.file_digest(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
