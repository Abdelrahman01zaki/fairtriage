"""Validated manifests for the three existing FairTriage benchmark grids."""

import json
import platform
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    normalize_fixed_quotas,
)

SCHEMA = "fairtriage.experiment"
SCHEMA_VERSION = 1
WORKFLOWS = ("base_grid", "specialty_grid", "repositioning_grid")
GENERATION_MODES = ("probabilistic", "fixed")


def _strict_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _quota_mapping(value: object, name: str) -> dict[TriageCategory, int]:
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a mapping")
    parsed: dict[TriageCategory, int] = {}
    for category_name, count in value.items():
        if not isinstance(category_name, str):
            raise ValueError(f"{name} category names must be strings")
        try:
            category = TriageCategory[category_name]
        except KeyError:
            raise ValueError(
                f"{name} contains unknown category {category_name!r}"
            ) from None
        if category in parsed:
            raise ValueError(f"{name} contains duplicate category {category_name}")
        parsed[category] = _strict_int(count, f"quota for {category_name}")
    return parsed


@dataclass(frozen=True, slots=True)
class ExperimentQuotaPlan:
    mode: str
    global_quotas: FixedQuotaConfig | None
    per_spec_quotas: tuple[tuple[str, FixedQuotaConfig], ...]

    def quota_for(self, spec_name: str) -> FixedQuotaConfig | None:
        if self.mode == "probabilistic":
            return None
        if self.global_quotas is not None:
            return self.global_quotas
        for name, quotas in self.per_spec_quotas:
            if name == spec_name:
                return quotas
        raise ValueError(f"no quota vector for participating spec {spec_name!r}")

    def as_dict(self) -> dict[str, object]:
        if self.mode == "probabilistic":
            return {"mode": "probabilistic", "global": None, "per_spec": None}
        if self.global_quotas is not None:
            return {
                "mode": "fixed",
                "global": self.global_quotas.as_dict(),
                "per_spec": None,
            }
        return {
            "mode": "fixed",
            "global": None,
            "per_spec": {
                name: quotas.as_dict() for name, quotas in self.per_spec_quotas
            },
        }


@dataclass(frozen=True, slots=True)
class ValidatedExperimentManifest:
    workflow: str
    selected_specs: tuple[tuple[str, ScenarioSpec, str], ...]
    seeds: tuple[int, ...]
    policies: tuple[str, ...]
    generation: ExperimentQuotaPlan
    horizon: float
    stay_minutes: float | None
    output: Path

    def to_dict(self) -> dict[str, object]:
        return {
            "schema": SCHEMA,
            "schema_version": SCHEMA_VERSION,
            "workflow": self.workflow,
            "selected_specs": [
                {"name": name, "spec_hash": spec_hash}
                for name, _spec, spec_hash in self.selected_specs
            ],
            "seeds": list(self.seeds),
            "policies": list(self.policies),
            "generation": self.generation.as_dict(),
            "simulation": {
                "horizon": self.horizon,
                "stay_minutes": self.stay_minutes,
            },
            "output": str(self.output),
        }


def _load_grid_specs(
    workflow: str,
    stay_minutes: float | None,
) -> Mapping[str, ScenarioSpec]:
    if workflow == "base_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs

        return grid_specs(stay_minutes)
    if workflow == "specialty_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import grid_specs

        return grid_specs(stay_minutes)
    if workflow == "repositioning_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_repositioning import (
            grid_specs,
        )

        return grid_specs(stay_minutes)
    raise ValueError(f"unknown workflow {workflow!r}")


def _grid_policies(workflow: str) -> tuple[str, ...]:
    if workflow == "base_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid import grid_policies

        return tuple(grid_policies())
    if workflow == "specialty_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import (
            grid_policies,
        )

        return tuple(grid_policies())
    if workflow == "repositioning_grid":
        from ai_intelligence_lab.fairtriage.benchmark.grid_repositioning import (
            grid_policies,
        )

        return tuple(grid_policies())
    raise ValueError(f"unknown workflow {workflow!r}")


def load_experiment_manifest(path: Path | str) -> ValidatedExperimentManifest:
    source = Path(path)
    try:
        raw = json.loads(
            source.read_text(encoding="utf-8"),
            parse_constant=lambda value: (_ for _ in ()).throw(
                ValueError(f"invalid JSON constant {value}")
            ),
        )
    except FileNotFoundError:
        raise ValueError(f"manifest does not exist: {source}") from None
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid manifest JSON: {error}") from None
    manifest = validate_experiment_manifest(raw)
    if manifest.output.exists():
        raise ValueError(f"output destination already exists: {manifest.output}")
    return manifest


def validate_experiment_manifest(
    document: Mapping[str, object],
) -> ValidatedExperimentManifest:
    """Validate an in-memory B1 manifest using the same rules as the file loader."""
    if not isinstance(document, Mapping):
        raise ValueError("experiment manifest must be a JSON object")
    raw = dict(document)
    if raw.get("schema") != SCHEMA:
        raise ValueError(f"manifest schema must be {SCHEMA!r}")
    schema_version = raw.get("schema_version")
    if isinstance(schema_version, bool) or not isinstance(schema_version, int):
        raise ValueError(f"unsupported schema_version: {schema_version!r}")
    if schema_version != SCHEMA_VERSION:
        raise ValueError(f"unsupported schema_version: {raw.get('schema_version')!r}")

    workflow = raw.get("workflow")
    if workflow not in WORKFLOWS:
        raise ValueError(f"unknown workflow {workflow!r}")

    seeds_raw = raw.get("seeds")
    if not isinstance(seeds_raw, list):
        raise ValueError("seeds must be a list")
    seeds: list[int] = []
    seen_seeds: set[int] = set()
    for value in seeds_raw:
        seed = _strict_int(value, "seed")
        if seed < 0:
            raise ValueError("seeds cannot be negative")
        if seed in seen_seeds:
            raise ValueError(f"duplicate seed {seed}")
        seen_seeds.add(seed)
        seeds.append(seed)
    if not seeds:
        raise ValueError("seeds cannot be empty")

    simulation = raw.get("simulation")
    if not isinstance(simulation, dict):
        raise ValueError("simulation must be an object")
    horizon = simulation.get("horizon", DEFAULT_HORIZON)
    if isinstance(horizon, bool) or not isinstance(horizon, (int, float)):
        raise ValueError("horizon must be a finite positive number")
    if horizon <= 0:
        raise ValueError("horizon must be a finite positive number")
    if not isinstance(horizon, float):
        horizon = float(horizon)
    import math

    if not math.isfinite(horizon):
        raise ValueError("horizon must be a finite positive number")

    stay_minutes = simulation.get("stay_minutes")
    if stay_minutes is not None:
        if isinstance(stay_minutes, bool) or not isinstance(stay_minutes, (int, float)):
            raise ValueError("stay_minutes must be a finite positive number or null")
        if stay_minutes <= 0:
            raise ValueError("stay_minutes must be a finite positive number or null")
        if not isinstance(stay_minutes, float):
            stay_minutes = float(stay_minutes)
        if not math.isfinite(stay_minutes):
            raise ValueError("stay_minutes must be a finite positive number or null")

    available_policies = _grid_policies(workflow)
    policies_raw = raw.get("policies")
    if not isinstance(policies_raw, list) or not policies_raw:
        raise ValueError("policies must be a non-empty list")
    if any(not isinstance(name, str) for name in policies_raw):
        raise ValueError("policy names must be strings")
    if len(set(policies_raw)) != len(policies_raw):
        raise ValueError("policies cannot contain duplicates")
    unknown = tuple(name for name in policies_raw if name not in available_policies)
    if unknown:
        raise ValueError(f"unknown policy names: {', '.join(unknown)}")
    policy_set = set(policies_raw)
    policies_raw = tuple(name for name in available_policies if name in policy_set)

    selected_raw = raw.get("selected_specs")
    if not isinstance(selected_raw, list) or not selected_raw:
        raise ValueError("selected_specs must be a non-empty list")

    selected: list[str] = []
    declared_hashes: dict[str, str] = {}
    for entry in selected_raw:
        if not isinstance(entry, dict):
            raise ValueError("selected_specs entries must be objects")
        name = entry.get("name")
        declared_hash = entry.get("spec_hash")
        if not isinstance(name, str) or not name:
            raise ValueError("selected spec identities must be non-empty strings")
        if not isinstance(declared_hash, str) or not declared_hash:
            raise ValueError(f"missing spec hash for selected spec {name!r}")
        if name in declared_hashes:
            raise ValueError("selected_specs cannot contain duplicate identities")
        declared_hashes[name] = declared_hash
        selected.append(name)

    specs = _load_grid_specs(workflow, stay_minutes)
    unknown_specs = tuple(name for name in selected if name not in specs)
    if unknown_specs:
        raise ValueError(
            f"unknown selected spec identities: {', '.join(unknown_specs)}"
        )
    selected_set = set(selected)
    ordered_selected = tuple(name for name in specs if name in selected_set)
    resolved_selected_specs: list[tuple[str, ScenarioSpec, str]] = []
    for name in ordered_selected:
        resolved_selected_specs.append((name, specs[name], declared_hashes[name]))

    generation = raw.get("generation")
    if not isinstance(generation, dict):
        raise ValueError("generation must be an object")
    mode = generation.get("mode")
    if mode not in GENERATION_MODES:
        raise ValueError(f"invalid generation mode {mode!r}")

    global_value = generation.get("global_quotas")
    per_spec_value = generation.get("per_spec_quotas")
    if global_value is not None and per_spec_value is not None:
        raise ValueError(
            "generation cannot specify global and per-spec quotas together"
        )

    if mode == "probabilistic":
        if global_value is not None or per_spec_value is not None:
            raise ValueError("probabilistic generation cannot contain fixed quotas")
        quota_plan = ExperimentQuotaPlan("probabilistic", None, ())
    else:
        if global_value is not None:
            if per_spec_value is not None:
                raise ValueError(
                    "generation cannot specify global and per-spec quotas together"
                )
            casualty_counts = {
                spec.casualties for _, spec, _ in resolved_selected_specs
            }
            if len(casualty_counts) != 1:
                raise ValueError(
                    "global quotas require all selected specs to have "
                    "equal casualty counts"
                )
            parsed = _quota_mapping(global_value, "global_quotas")
            config = normalize_fixed_quotas(resolved_selected_specs[0][1], parsed)
            quota_plan = ExperimentQuotaPlan("fixed", config, ())
        elif per_spec_value is not None:
            if not isinstance(per_spec_value, dict):
                raise ValueError("per_spec_quotas must be an object")
            if set(per_spec_value) != {
                name for name, _spec, _hash in resolved_selected_specs
            }:
                raise ValueError(
                    "per-spec quotas must contain exactly every selected spec"
                )
            normalized: list[tuple[str, FixedQuotaConfig]] = []
            for name, spec, _hash in resolved_selected_specs:
                parsed = _quota_mapping(
                    per_spec_value[name], f"per-spec quota for {name}"
                )
                normalized.append((name, normalize_fixed_quotas(spec, parsed)))
            quota_plan = ExperimentQuotaPlan("fixed", None, tuple(normalized))
        else:
            raise ValueError(
                "fixed generation requires global_quotas or per_spec_quotas"
            )

    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    final_selected_specs: list[tuple[str, ScenarioSpec, str]] = []
    for name, spec, _declared_hash in resolved_selected_specs:
        actual_hash = spec_hash(spec, fixed_quotas=quota_plan.quota_for(name))
        if declared_hashes[name] != actual_hash:
            raise ValueError(f"spec hash mismatch for selected spec {name!r}")
        final_selected_specs.append((name, spec, actual_hash))

    output = raw.get("output")
    if not isinstance(output, str) or not output:
        raise ValueError("output must be a non-empty destination string")
    output_path = Path(output)

    return ValidatedExperimentManifest(
        workflow=workflow,
        selected_specs=tuple(final_selected_specs),
        seeds=tuple(seeds),
        policies=tuple(policies_raw),
        generation=quota_plan,
        horizon=horizon,
        stay_minutes=stay_minutes,
        output=output_path,
    )


def canonical_manifest_json(manifest: ValidatedExperimentManifest) -> str:
    return json.dumps(
        manifest.to_dict(), sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def runtime_provenance(invocation: tuple[str, ...]) -> dict[str, object]:
    import subprocess

    revision = "unavailable"
    with suppress(Exception):
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
    return {
        "git_revision": revision,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "invocation": list(invocation),
    }
