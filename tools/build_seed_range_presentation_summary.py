"""Verify the completed seed-100-219 bundle and derive its frontend summary."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from dataclasses import fields, is_dataclass
from pathlib import Path

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark import grid
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    metric_by_name,
    paired_values,
)
from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    canonical_manifest_json,
    validate_experiment_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.records import generation_manifest
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records

ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = Path("defense-research/experiment-seeds-100-219.json")
OUTPUT_DIRECTORY = Path("defense-research/synthetic-b1-a2-w0-seeds-100-219")
SUMMARY_PATH = Path("apps/web/public/research-results/experiment-seeds-100-219.json")
EXPECTED_MANIFEST_FILE_SHA256 = (
    "5d426fd399148a946661300711676a5fe8c2c3d01f16fa12c1d199bfdca9719a"
)
EXPECTED_SPECIFICATION_SHA256 = (
    "f28fcadb5ea1661aea03f224bc40dd630679ee79c54eda3e8e95bb105433e111"
)
EXPECTED_SEEDS = tuple(range(100, 220))
POLICY_ORDER = ("greedy", "greedy_fifo")
EXPECTED_FILES = frozenset(
    {"experiment.json", "generation.jsonl", "records.jsonl", "status.json"}
)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _assert_finite(value: object, location: str) -> None:
    if isinstance(value, float) and not is_finite_number(value):
        raise ValueError(f"non-finite numeric value at {location}")
    if is_dataclass(value):
        for field in fields(value):
            _assert_finite(getattr(value, field.name), f"{location}.{field.name}")
    elif isinstance(value, (tuple, list)):
        for index, item in enumerate(value):
            _assert_finite(item, f"{location}[{index}]")


def _verified_summary() -> dict[str, object]:
    manifest_path = ROOT / MANIFEST_PATH
    manifest_bytes = manifest_path.read_bytes()
    manifest_file_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
    if manifest_file_sha256 != EXPECTED_MANIFEST_FILE_SHA256:
        raise ValueError("planned manifest file digest does not match approval")

    manifest = validate_experiment_manifest(json.loads(manifest_bytes.decode("utf-8")))
    if (
        manifest.workflow != "base_grid"
        or len(manifest.selected_specs) != 1
        or manifest.selected_specs[0][0] != "b1_a2_w0"
        or manifest.selected_specs[0][2] != EXPECTED_SPECIFICATION_SHA256
        or manifest.seeds != EXPECTED_SEEDS
        or manifest.policies != POLICY_ORDER
        or len(manifest.seeds) * len(manifest.policies) != 240
        or manifest.output != OUTPUT_DIRECTORY
    ):
        raise ValueError("planned manifest differs from the approved experiment")

    bundle = ROOT / OUTPUT_DIRECTORY
    if not bundle.is_dir():
        raise ValueError("completed experiment bundle is missing")
    inventory = {item.name for item in bundle.iterdir()}
    if inventory != EXPECTED_FILES:
        raise ValueError("completed experiment bundle inventory is not canonical")

    bundle_manifest_path = bundle / "experiment.json"
    bundle_manifest_bytes = bundle_manifest_path.read_bytes()
    if bundle_manifest_bytes != (canonical_manifest_json(manifest) + "\n").encode(
        "utf-8"
    ):
        raise ValueError("bundle manifest differs from the validated plan")

    generation_path = bundle / "generation.jsonl"
    generation_lines = generation_path.read_text(encoding="utf-8").splitlines()
    if len(generation_lines) != len(EXPECTED_SEEDS):
        raise ValueError("generation metadata does not cover every planned seed")
    specification = manifest.selected_specs[0][1]
    for seed, line in zip(EXPECTED_SEEDS, generation_lines, strict=True):
        row = json.loads(line)
        expected = generation_manifest(
            "b1_a2_w0", specification, seed, fixed_quotas=None
        )
        if row != expected:
            raise ValueError(f"generation metadata mismatch for seed {seed}")

    records_path = bundle / "records.jsonl"
    records = read_records(records_path)
    expected_pairs = {
        (seed, policy) for seed in EXPECTED_SEEDS for policy in POLICY_ORDER
    }
    actual_pairs = {(record.seed, record.policy_name) for record in records}
    if (
        len(records) != 240
        or len(actual_pairs) != 240
        or actual_pairs != expected_pairs
    ):
        raise ValueError("records do not match the complete seed-policy product")
    if any(
        record.spec_name != "b1_a2_w0"
        or record.spec_hash != EXPECTED_SPECIFICATION_SHA256
        for record in records
    ):
        raise ValueError("record specification identity does not match the plan")
    for index, record in enumerate(records):
        _assert_finite(record, f"record[{index}]")

    status_path = bundle / "status.json"
    status_bytes = status_path.read_bytes()
    status = json.loads(status_bytes.decode("utf-8"))
    if status.get("status") != "complete" or status.get("record_count") != 240:
        raise ValueError("completion marker does not match the verified records")

    seeds = EXPECTED_SEEDS
    red = next(
        row
        for row in grid.summarize(
            records,
            min_pairs=100,
            metric="red_served",
            expected_seeds=seeds,
        )
        if row.cell == "b1_a2_w0"
    )
    total = next(
        row
        for row in grid.summarize(
            records,
            min_pairs=100,
            metric="total_wait",
            expected_seeds=seeds,
        )
        if row.cell == "b1_a2_w0"
    )
    if red.coverage is None or red.summary is None or total.summary is None:
        raise ValueError("the planned coverage threshold was not met")

    red_pairs = paired_values(
        records,
        "b1_a2_w0",
        POLICY_ORDER[0],
        POLICY_ORDER[1],
        metric_by_name("red_served"),
    )
    total_pairs = paired_values(
        records,
        "b1_a2_w0",
        POLICY_ORDER[0],
        POLICY_ORDER[1],
        metric_by_name("total_wait"),
    )
    red_both_missing = sum(
        first is None and second is None for first, second in red_pairs
    )
    red_first_missing = sum(
        first is None and second is not None for first, second in red_pairs
    )
    red_second_missing = sum(
        first is not None and second is None for first, second in red_pairs
    )
    red_valid = sum(
        first is not None and second is not None for first, second in red_pairs
    )
    if (
        red_valid != red.coverage.valid_metric_pairs
        or red_both_missing != red.coverage.missing_metric_both
        or red_first_missing != red.coverage.missing_metric_first
        or red_second_missing != red.coverage.missing_metric_second
    ):
        raise ValueError("RED pair classifications disagree with PairCoverage")

    first_total = [first for first, _second in total_pairs if first is not None]
    second_total = [second for _first, second in total_pairs if second is not None]
    if len(first_total) != len(seeds) or len(second_total) != len(seeds):
        raise ValueError("total-wait comparison has missing values")
    total_difference_pairs = [
        first - second
        for first, second in total_pairs
        if first is not None and second is not None
    ]
    if len(total_difference_pairs) != len(seeds):
        raise ValueError("total-wait paired differences are incomplete")

    recorded_invocation = status.get("invocation")
    expected_invocation = [
        "python",
        "-m",
        "ai_intelligence_lab.fairtriage.benchmark.experiment",
        str(MANIFEST_PATH),
    ]
    invocation_log_matches = recorded_invocation == expected_invocation

    return {
        "schema": "fairtriage.frontend-research-summary",
        "schema_version": 1,
        "experiment": {
            "id": "synthetic-b1-a2-w0-seeds-100-219",
            "status": "complete",
            "workflow": manifest.workflow,
            "specification_name": "b1_a2_w0",
            "specification_sha256": EXPECTED_SPECIFICATION_SHA256,
            "seed_start": 100,
            "seed_end": 219,
            "seed_count": 120,
            "record_count": 240,
            "policies": list(POLICY_ORDER),
        },
        "provenance": {
            "repository_revision": status.get("git_revision"),
            "manifest_file_sha256": manifest_file_sha256,
            "bundle_manifest_sha256": _digest(bundle_manifest_path),
            "generation_sha256": _digest(generation_path),
            "records_sha256": _digest(records_path),
            "status_sha256": hashlib.sha256(status_bytes).hexdigest(),
            "artifact_inventory": sorted(inventory),
            "recorded_invocation_matches_observed_command": invocation_log_matches,
        },
        "metrics": {
            "policy_order": list(POLICY_ORDER),
            "sign_convention": "greedy - greedy_fifo",
            "red_served": {
                "state": red.status,
                "expected_pair_count": red.coverage.expected_pairs,
                "valid_pair_count": red.coverage.valid_metric_pairs,
                "missing_pair_both": red.coverage.missing_metric_both,
                "missing_pair_first_only": red.coverage.missing_metric_first,
                "missing_pair_second_only": red.coverage.missing_metric_second,
                "invalid_pair_count": red.coverage.invalid_metric_pairs,
                "minimum_valid_pair_count": 100,
                "mean_paired_difference": red.summary.mean,
                "interval_lower": red.summary.low,
                "interval_upper": red.summary.high,
                "positive_difference_share": red.summary.share_positive,
                "negative_difference_share": red.summary.share_negative,
                "resample_count": 2000,
                "confidence_level": 0.95,
                "analysis_seed": 0,
            },
            "total_wait": {
                "state": total.status,
                "valid_pair_count": total.summary.n,
                "expected_pair_count": len(seeds),
                "mean_total_wait_by_policy": {
                    POLICY_ORDER[0]: math.fsum(first_total) / len(first_total),
                    POLICY_ORDER[1]: math.fsum(second_total) / len(second_total),
                },
                "mean_paired_difference": total.summary.mean,
                "positive_difference_count": sum(
                    difference > 0 for difference in total_difference_pairs
                ),
                "negative_difference_count": sum(
                    difference < 0 for difference in total_difference_pairs
                ),
                "interval_lower": total.summary.low,
                "interval_upper": total.summary.high,
                "positive_difference_share": total.summary.share_positive,
                "negative_difference_share": total.summary.share_negative,
                "exact_zero_difference_count": sum(
                    difference == 0 for difference in total_difference_pairs
                ),
                "resample_count": 2000,
                "confidence_level": 0.95,
                "analysis_seed": 0,
            },
        },
        "scope": {
            "synthetic": True,
            "clinical_validation": False,
            "real_world_effectiveness": False,
            "policy_superiority_conclusion": False,
            "interpretation": (
                "Exploratory results from one synthetic simultaneous-arrival "
                "stress specification; they do not establish clinical benefit, "
                "real-world effectiveness, or policy superiority."
            ),
            "missing_red_note": (
                "RED was absent in five paired scenarios. Those observations "
                "remain unavailable and were not treated as zero."
            ),
            "invocation_metadata_note": (
                None
                if invocation_log_matches
                else (
                    "The bundle status invocation field duplicates the manifest "
                    "argument; the executed command is recorded separately from "
                    "the authorized run."
                )
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--replace",
        action="store_true",
        help="replace the previously generated presentation summary",
    )
    args = parser.parse_args()

    output = ROOT / SUMMARY_PATH
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists() and not args.replace:
        raise FileExistsError(
            f"{SUMMARY_PATH} already exists; use --replace after reviewing "
            "the source bundle"
        )

    summary = _verified_summary()
    encoded = json.dumps(summary, indent=2, sort_keys=True, allow_nan=False) + "\n"
    temporary = output.with_name(f".{output.name}.tmp")
    if temporary.exists():
        raise FileExistsError(
            f"summary staging destination already exists: {temporary}"
        )
    with temporary.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(encoded)
    temporary.replace(output)
    print(f"wrote verified presentation summary: {SUMMARY_PATH}")
    print(f"summary_sha256={hashlib.sha256(encoded.encode('utf-8')).hexdigest()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
