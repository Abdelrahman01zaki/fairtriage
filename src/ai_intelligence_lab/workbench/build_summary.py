"""Build the small summary file the workbench grid view reads.

It re-uses the ``summarize`` functions of the two benchmark grids and adds no
statistics of its own. The result names the saved run it came from by sha256,
so every number on the page can be traced to a file.

    python -m ai_intelligence_lab.workbench.build_summary \
        --plain runs/grid3.jsonl --specialty runs/spec1000.jsonl --out summary.json
"""

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.benchmark.stats import PairedSummary
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

NOTE = (
    "Illustrative simulated data, not a real incident. n counts the seeds where "
    "the metric is defined for both policies, so it can be below the seed count."
)
METRIC = "share of red casualties served, first policy minus second policy"


def _cell(name: str, spec: ScenarioSpec, summary: PairedSummary) -> dict[str, Any]:
    return {
        "cell": name,
        "beds": spec.beds_per_hospital,
        "ambulances": spec.ambulances,
        "window": spec.report_window,
        "n": summary.n,
        "mean": summary.mean,
        "low": summary.low,
        "high": summary.high,
        "share_positive": summary.share_positive,
        "share_negative": summary.share_negative,
    }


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
    return {
        "source": _source(path, records),
        "comparisons": [
            {
                "first": grid.TRIAGE,
                "second": grid.FIRST_COME,
                "cells": [_cell(r.cell, specs[r.cell], r.summary) for r in rows],
            }
        ],
    }


def _specialty_block(path: Path, min_pairs: int) -> dict[str, Any]:
    records = read_records(path)
    specs = grid_specialty.grid_specs()
    rows = grid_specialty.summarize(records, min_pairs=min_pairs)
    return {
        "source": _source(path, records),
        "comparisons": [
            {
                "first": first,
                "second": second,
                "cells": [
                    _cell(r.cell, specs[r.cell], r.summary)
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
    return {
        "note": NOTE,
        "metric": METRIC,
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
    text = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    args.out.write_text(text, encoding="utf-8", newline="\n")
    print(f"sha256: {grid.file_digest(args.out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
