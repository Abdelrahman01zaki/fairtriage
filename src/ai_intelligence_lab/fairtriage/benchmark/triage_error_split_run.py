"""Run the under-triage versus over-triage split and save the result.

    python -m ai_intelligence_lab.fairtriage.benchmark.triage_error_split_run \
        --out runs/triage_error_split.json

The error rates are assumptions, not field data. The file is sorted JSON with
numbers rounded to six places, and its sha256 is printed.
"""

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
from ai_intelligence_lab.fairtriage.benchmark.stats import paired_summary
from ai_intelligence_lab.fairtriage.benchmark.triage_error_split import (
    DIRECTIONS,
    directed_incident,
    sweep_directed,
)
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)

CELLS = ("b1_a2_w0", "b1_a2_w60", "b2_a2_w60")
RATES = (0.05, 0.1, 0.2)

Row = dict[str, float | int | str | None]


def _format_rate(value: float | int | str | None) -> str:
    if value is None:
        return "unavailable"
    return f"{float(value):.3f}"


def _changed_details(
    spec: ScenarioSpec, seeds: Sequence[int], rate: float, direction: str
) -> tuple[float | None, int]:
    changed = total = 0
    for seed in seeds:
        incident = generate_scenario(spec, seed=seed).incident
        seen = directed_incident(incident, rate, seed, direction)
        for real, got in zip(incident.casualties, seen.casualties, strict=True):
            total += 1
            changed += real.category is not got.category
    return (changed / total if total else None), total


def _changed_share(
    spec: ScenarioSpec, seeds: Sequence[int], rate: float, direction: str
) -> float | None:
    share, _ = _changed_details(spec, seeds, rate, direction)
    return share


def run(
    seeds: Sequence[int],
    cells: Sequence[str] = CELLS,
    rates: Sequence[float] = RATES,
) -> dict[str, list[Row]]:
    """Per cell, rate and direction: the gap and the share of changed categories."""
    specs = grid_specs()
    seeds = tuple(seeds)
    result: dict[str, list[Row]] = {}
    for cell in cells:
        spec = specs[cell]
        rows: list[Row] = []
        for rate in rates:
            if (
                isinstance(rate, bool)
                or not isinstance(rate, (int, float))
                or not is_finite_number(rate)
                or not 0.0 <= rate <= 1.0
            ):
                raise ValueError("error rate must be a finite value between 0 and 1")
            for direction in DIRECTIONS:
                summary = paired_summary(sweep_directed(spec, seeds, rate, direction))
                share, total = _changed_details(spec, seeds, rate, direction)
                rows.append(
                    {
                        "error_rate": rate,
                        "direction": direction,
                        "n": summary.n,
                        "mean": round(summary.mean, 6),
                        "low": round(summary.low, 6),
                        "high": round(summary.high, 6),
                        "changed_share": (None if share is None else round(share, 6)),
                        "total_casualties": total,
                    }
                )
        result[cell] = rows
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    seeds = tuple(range(args.first, args.first + args.count))
    cells = run(seeds)
    payload = {"first_seed": args.first, "seed_count": args.count, "cells": cells}
    text = json.dumps(payload, sort_keys=True, indent=2, allow_nan=False) + "\n"
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))

    print("cell | e direction n mean low high changed_share")
    for cell, rows in cells.items():
        for r in rows:
            print(
                f"{cell} | {r['error_rate']} {r['direction']} {r['n']} "
                f"{_format_rate(r['mean'])} {_format_rate(r['low'])} "
                f"{_format_rate(r['high'])} {_format_rate(r['changed_share'])}"
            )
    print("sha256", hashlib.sha256(text.encode("utf-8")).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
