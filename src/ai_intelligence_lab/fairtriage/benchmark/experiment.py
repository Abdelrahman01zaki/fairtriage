"""Shared manifest CLI for fixed-quota and probabilistic grid experiments."""

import argparse
import json
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    load_experiment_manifest,
    canonical_manifest_json,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import write_records


def _git_revision() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    except Exception:
        return "unavailable"


def _fixed_quota_argument(manifest):
    if manifest.generation.mode == "probabilistic":
        return None
    if manifest.generation.global_quotas is not None:
        return manifest.generation.global_quotas
    return {
        name: quotas
        for name, quotas in manifest.generation.per_spec_quotas
    }


def _dispatch(manifest, argv: tuple[str, ...]):
    """Dispatch exactly the manifest-selected grid specs and policy IDs."""
    fixed_quotas = _fixed_quota_argument(manifest)
    selected_specs = tuple(name for name, _spec, _hash in manifest.selected_specs)
    selected_policies = tuple(manifest.policies)

    if manifest.workflow == "base_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid import run_grid
        records = run_grid(
            manifest.seeds,
            stay_minutes=manifest.stay_minutes,
            horizon=manifest.horizon,
            fixed_quotas=fixed_quotas,
            selected_specs=selected_specs,
            selected_policies=selected_policies,
        )
        return records, ()

    if manifest.workflow == "specialty_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import run_grid
        records = run_grid(
            manifest.seeds,
            stay_minutes=manifest.stay_minutes,
            horizon=manifest.horizon,
            fixed_quotas=fixed_quotas,
            selected_specs=selected_specs,
            selected_policies=selected_policies,
        )
        return records, ()

    if manifest.workflow == "repositioning_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_repositioning import run_grid
        records = run_grid(
            manifest.seeds,
            stay_minutes=manifest.stay_minutes,
            horizon=manifest.horizon,
            fixed_quotas=fixed_quotas,
            selected_specs=selected_specs,
            selected_policies=selected_policies,
        )
        return records, ()
    raise ValueError(f"unknown workflow {manifest.workflow!r}")


def _write_bundle(manifest, dispatch_result, invocation: tuple[str, ...]) -> None:
    if isinstance(dispatch_result, tuple) and len(dispatch_result) == 2:
        records, pairs = dispatch_result
    else:
        records, pairs = dispatch_result, ()
    if manifest.output.exists():
        raise ValueError(f"output destination already exists: {manifest.output}")

    parent = manifest.output.parent
    parent.mkdir(parents=True, exist_ok=True)

    staging = parent / f".{manifest.output.name}.tmp"
    if staging.exists():
        raise ValueError(f"staging destination already exists: {staging}")

    # Keep this directory on any failure so partial artifacts remain diagnosable.
    # No complete status marker is written until the data directory is published.
    staging.mkdir()
    experiment_path = staging / "experiment.json"
    experiment_path.write_text(
        canonical_manifest_json(manifest) + "\n",
        encoding="utf-8",
        newline="\n",
    )

    generation_path = staging / "generation.jsonl"
    with generation_path.open("x", encoding="utf-8", newline="\n") as handle:
        for name, spec, spec_hash in manifest.selected_specs:
            quotas = manifest.generation.quota_for(name)
            for seed in manifest.seeds:
                from ai_intelligence_lab.fairtriage.benchmark.records import generation_manifest
                row = generation_manifest(name, spec, seed, fixed_quotas=quotas)
                handle.write(json.dumps(row, sort_keys=True, allow_nan=False) + "\n")

    write_records(staging / "records.jsonl", records)

    if pairs:
        paired = staging / "paired"
        paired.mkdir()
        from ai_intelligence_lab.fairtriage.benchmark.paired_run import write_paired_sidecar
        for pair in pairs:
            pair_path = paired / f"{pair.spec_name}-seed-{pair.seed}.jsonl"
            write_paired_sidecar(pair_path, pair)

    status_json = json.dumps({
        "status": "complete",
        "git_revision": _git_revision(),
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "invocation": list(invocation),
        "record_count": len(records),
    }, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"

    staging.rename(manifest.output)

    # Completion is the final publication marker. If this write fails, leave the
    # published directory without status.json so readers cannot treat it as complete.
    status_staging = manifest.output / ".status.json.tmp"
    status_path = manifest.output / "status.json"
    with status_staging.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(status_json)
        handle.flush()
        os.fsync(handle.fileno())
    status_staging.rename(status_path)


def main(argv: Sequence[str] | None = None) -> int:
    args = tuple(argv) if argv is not None else tuple(sys.argv[1:])
    parser = argparse.ArgumentParser(
        prog="python -m ai_intelligence_lab.fairtriage.benchmark.experiment",
        description="Run one of the three existing FairTriage grids from a validated manifest.",
    )
    parser.add_argument("manifest", type=Path)
    parsed = parser.parse_args(args)

    try:
        manifest = load_experiment_manifest(parsed.manifest)
        dispatch_result = _dispatch(manifest, args)
        _write_bundle(manifest, dispatch_result, ("python", "-m", "ai_intelligence_lab.fairtriage.benchmark.experiment", str(parsed.manifest), *args))
    except (ValueError, OSError, FileExistsError) as error:
        print(f"experiment manifest error: {error}", file=sys.stderr)
        return 2
    print(f"experiment complete: {manifest.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
