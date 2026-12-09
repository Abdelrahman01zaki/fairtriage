"""Run the triage error sensitivity experiment and save the result.

    python -m ai_intelligence_lab.fairtriage.benchmark.triage_error_run \
        --out runs/triage_error.json

The error rates are assumptions, not field data. The file is sorted JSON with
numbers rounded to six places, and its sha256 is printed so a run can be
checked later.
"""

import argparse
import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
from ai_intelligence_lab.fairtriage.benchmark.stats import paired_summary
from ai_intelligence_lab.fairtriage.benchmark.triage_error import (
    confusion,
    misread_incident,
    sweep,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)

CELLS = ("b1_a2_w0", "b1_a2_w60", "b2_a2_w60")
RATES = (0.0, 0.05, 0.1, 0.2)

Row = dict[str, float | int]


def _error_shares(
    spec: ScenarioSpec, seeds: Sequence[int], rate: float
) -> dict[str, float]:
    """Misclassified share, RED seen as another category, other seen as RED."""
    total = wrong = red_total = red_missed = other_total = other_as_red = 0
    for seed in seeds:
        incident = generate_scenario(spec, seed=seed).incident
        table = confusion(incident, misread_incident(incident, rate, seed))
        for (true, seen), count in table.items():
            total += count
            if true is not seen:
                wrong += count
            if true is TriageCategory.RED:
                red_total += count
                if seen is not TriageCategory.RED:
                    red_missed += count
            else:
                other_total += count
                if seen is TriageCategory.RED:
                    other_as_red += count
    return {
        "misclassified": wrong / total,
        "red_seen_as_other": red_missed / red_total if red_total else 0.0,
        "other_seen_as_red": other_as_red / other_total if other_total else 0.0,
    }


def run(
    seeds: Sequence[int],
    cells: Sequence[str] = CELLS,
    rates: Sequence[float] = RATES,
) -> dict[str, list[Row]]:
    """For each cell and error rate: triage minus FIFO in RED served, and errors."""
    specs = grid_specs()
    seeds = tuple(seeds)
    result: dict[str, list[Row]] = {}
    for cell in cells:
        spec = specs[cell]
        rows: list[Row] = []
        for rate in rates:
            summary = paired_summary(sweep(spec, seeds, rate))
            shares = _error_shares(spec, seeds, rate)
            row: Row = {
                "error_rate": rate,
                "n": summary.n,
                "mean": round(summary.mean, 6),
                "low": round(summary.low, 6),
                "high": round(summary.high, 6),
                "share_positive": round(summary.share_positive, 6),
                "share_negative": round(summary.share_negative, 6),
            }
            row.update({name: round(value, 6) for name, value in shares.items()})
            rows.append(row)
        result[cell] = rows
    return result


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--first", type=int, default=1)
    parser.add_argument("--count", type=int, default=1000)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    seeds = tuple(range(args.first, args.first + args.count))
    payload = {
        "first_seed": args.first,
        "seed_count": args.count,
        "cells": run(seeds),
    }
    text = json.dumps(payload, sort_keys=True, indent=2) + "\n"
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(text.encode("utf-8"))

    print("cell | e n mean low high misclassified red_as_other other_as_red")
    for cell, rows in payload["cells"].items():
        for r in rows:
            print(
                f"{cell} | {r['error_rate']} {r['n']} {r['mean']:.3f} "
                f"{r['low']:.3f} {r['high']:.3f} {r['misclassified']:.3f} "
                f"{r['red_seen_as_other']:.3f} {r['other_seen_as_red']:.3f}"
            )
    print("sha256", hashlib.sha256(text.encode("utf-8")).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
