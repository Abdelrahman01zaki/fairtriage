"""All four metrics for grid3 and spec1000; red_served checked against the JSON."""

import json
import sys
import time
from pathlib import Path
from typing import Any

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.comparison import METRIC_NAMES
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records

PLAIN = Path("runs/grid3.jsonl")
SPECIALTY = Path("runs/spec1000.jsonl")
STORED = Path("src/ai_intelligence_lab/workbench/data/grid_summary.json")
BETTER = {"red_served": 1, "red_wait": -1, "black_wait": -1, "total_wait": -1}
SHORT = {"red_served": "rs", "red_wait": "rw", "black_wait": "bw", "total_wait": "tw"}
FIELDS = ("n", "mean", "low", "high", "share_positive", "share_negative")

Key = tuple[str, str, str, str]


def favour(summary: Any, sign: int) -> tuple[int, int, str]:
    """Seeds that favour the first and the second policy, and the interval mark."""
    pos = round(summary.share_positive * summary.n)
    neg = round(summary.share_negative * summary.n)
    first, second = (pos, neg) if sign > 0 else (neg, pos)
    if pos == 0 and neg == 0:
        mark = "="
    elif summary.low > 0 or summary.high < 0:
        mark = "F" if sign * summary.mean > 0 else "S"
    else:
        mark = "?"
    return first, second, mark


def collect(
    rows: Any, grid_name: str, metric: str, table: dict[Key, dict[str, Any]]
) -> int:
    count = 0
    for row in rows:
        first = getattr(row, "first", grid.TRIAGE)
        second = getattr(row, "second", grid.FIRST_COME)
        key = (grid_name, first, second, row.cell)
        table.setdefault(key, {})[metric] = row.summary
        count += 1
    return count


def run_grid(
    grid_name: str, path: Path, module: Any, table: dict[Key, dict[str, Any]]
) -> None:
    start = time.perf_counter()
    records = read_records(path)
    print(f"{grid_name}: read {len(records)} records in "
          f"{time.perf_counter() - start:.1f} s")
    for metric in METRIC_NAMES:
        start = time.perf_counter()
        try:
            rows = module.summarize(records, metric=metric)
        except ValueError as error:
            print(f"{grid_name} {metric}: refused: {error}")
            continue
        count = collect(rows, grid_name, metric, table)
        print(f"{grid_name} {metric}: {count} rows in "
              f"{time.perf_counter() - start:.1f} s")


def control(table: dict[Key, dict[str, Any]]) -> None:
    stored = json.loads(STORED.read_text(encoding="utf-8"))
    checked = mismatched = missing = 0
    for grid_name, block in stored["grids"].items():
        for comparison in block["comparisons"]:
            for cell in comparison["cells"]:
                key = (grid_name, comparison["first"], comparison["second"],
                       cell["cell"])
                summary = table.get(key, {}).get("red_served")
                if summary is None:
                    missing += 1
                    continue
                checked += 1
                if any(getattr(summary, f) != cell[f] for f in FIELDS):
                    mismatched += 1
                    print(f"MISMATCH {key}")
    print(f"control red_served: checked={checked} mismatched={mismatched} "
          f"missing={missing}")


def main() -> int:
    if set(BETTER) != set(METRIC_NAMES):
        print(f"unknown metrics: {METRIC_NAMES}")
        return 1
    table: dict[Key, dict[str, Any]] = {}
    run_grid("plain", PLAIN, grid, table)
    run_grid("specialty", SPECIALTY, grid_specialty, table)
    control(table)
    trades = 0
    for key, metrics in table.items():
        parts = []
        marks = set()
        for metric in METRIC_NAMES:
            if metric not in metrics:
                parts.append(f"{SHORT[metric]} ---")
                continue
            first, second, mark = favour(metrics[metric], BETTER[metric])
            marks.add(mark)
            parts.append(f"{SHORT[metric]} {first:>3}/{second:<3}{mark}")
        tag = " TRADE" if {"F", "S"} <= marks else ""
        trades += bool(tag)
        grid_name, first_name, second_name, cell = key
        print(f"{grid_name[:5]} {first_name}-{second_name} {cell:<10} "
              + " | ".join(parts) + tag)
    print(f"rows={len(table)} trade_rows={trades}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
