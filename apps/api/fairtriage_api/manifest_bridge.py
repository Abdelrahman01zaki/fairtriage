"""Strict UI request boundary for the existing B1 experiment manifest."""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import TypeAlias

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictFloat,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
)

from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
    GENERATION_MODES,
    SCHEMA,
    SCHEMA_VERSION,
    WORKFLOWS,
    ValidatedExperimentManifest,
    _grid_policies,
    _load_grid_specs,
    validate_experiment_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.benchmark.runner import DEFAULT_HORIZON
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    normalize_fixed_quotas,
)
from fairtriage_api.errors import ApiError, ApiErrorCode

StrictNumber: TypeAlias = StrictInt | StrictFloat


class GenerationRequest(BaseModel):
    """The generation fields supported by B1, with no extension fields."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        revalidate_instances="always",
    )

    mode: StrictStr
    global_quotas: dict[StrictStr, StrictInt] | None = None
    per_spec_quotas: dict[StrictStr, dict[StrictStr, StrictInt]] | None = None


class SimulationRequest(BaseModel):
    """The simulation fields and defaults used by the B1 validator."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        revalidate_instances="always",
    )

    horizon: StrictNumber = DEFAULT_HORIZON
    stay_minutes: StrictNumber | None = None


class UiExperimentRequest(BaseModel):
    """Constrained choices only; hashes and output paths are server-owned."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        revalidate_instances="always",
    )

    workflow: StrictStr
    specifications: list[StrictStr] = Field(min_length=1)
    seeds: list[StrictInt] = Field(min_length=1)
    policies: list[StrictStr] = Field(min_length=1)
    generation: GenerationRequest
    simulation: SimulationRequest

    @field_validator("specifications", "seeds", "policies")
    @classmethod
    def reject_duplicate_choices(cls, values: list[object]) -> list[object]:
        if len(values) != len(set(values)):
            raise ValueError("duplicate choices are not allowed")
        return values


def _contains_pydantic_instance(value: object) -> bool:
    if isinstance(value, BaseModel):
        return True
    if isinstance(value, Mapping):
        return any(
            _contains_pydantic_instance(key) or _contains_pydantic_instance(item)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple)):
        return any(_contains_pydantic_instance(item) for item in value)
    return False


def validate_ui_request(document: Mapping[str, object]) -> UiExperimentRequest:
    """Validate the original untrusted mapping; never reconstruct from a model."""
    if not isinstance(document, Mapping) or _contains_pydantic_instance(document):
        raise ApiError(ApiErrorCode.INVALID_REQUEST)
    try:
        return UiExperimentRequest.model_validate(document)
    except ValidationError as error:
        raise ApiError(ApiErrorCode.INVALID_REQUEST) from error


def _server_output_path(value: object) -> Path:
    """Accept only an absolute, unused server allocation; do not resolve its root."""
    if not isinstance(value, Path):
        raise ApiError(ApiErrorCode.HTTP_ERROR)

    try:
        raw_path = os.fspath(value)
        if (
            not value.is_absolute()
            or value.parent == value
            or "\x00" in raw_path
            or ".." in value.parts
        ):
            raise ApiError(ApiErrorCode.HTTP_ERROR)
        is_reserved = getattr(os.path, "isreserved", None)
        if is_reserved is not None and is_reserved(raw_path):
            raise ApiError(ApiErrorCode.HTTP_ERROR)
        if value.exists():
            raise ApiError(ApiErrorCode.HTTP_ERROR)
    except (OSError, ValueError):
        raise ApiError(ApiErrorCode.HTTP_ERROR) from None
    return value


def _category_quotas(
    quotas: dict[str, int],
) -> dict[TriageCategory, int]:
    return {TriageCategory[name]: count for name, count in quotas.items()}


def _hash_for_spec(
    name: str,
    spec: ScenarioSpec,
    generation: GenerationRequest,
) -> str:
    """Use engine quota normalization and hash functions; never hash UI fields."""
    if generation.mode != "fixed":
        return spec_hash(spec)

    if generation.global_quotas is not None and generation.per_spec_quotas is None:
        raw_quotas = generation.global_quotas
    elif generation.global_quotas is None and generation.per_spec_quotas is not None:
        raw_quotas = generation.per_spec_quotas.get(name)
        if raw_quotas is None:
            # The B1 validator reports the incomplete per-spec mapping.
            return spec_hash(spec)
    else:
        # B1 reports conflicting or missing quota configuration before hash checks.
        return spec_hash(spec)

    try:
        normalized = normalize_fixed_quotas(spec, _category_quotas(raw_quotas))
    except (KeyError, TypeError, ValueError):
        # Preserve the B1 validator's authoritative error and ordering.
        return spec_hash(spec)
    return spec_hash(spec, fixed_quotas=normalized)


def build_validated_manifest(
    document: Mapping[str, object],
    *,
    server_output_allocation: Path,
) -> ValidatedExperimentManifest:
    """Validate the original UI mapping and translate it to the authoritative B1 model."""
    request = validate_ui_request(document)
    output = _server_output_path(server_output_allocation)

    if request.workflow not in WORKFLOWS:
        raise ApiError(ApiErrorCode.INVALID_MANIFEST)

    try:
        # These private engine helpers are the exact registries used by B1 itself.
        specs = _load_grid_specs(request.workflow, request.simulation.stay_minutes)
        policies = _grid_policies(request.workflow)
    except (TypeError, ValueError, KeyError):
        raise ApiError(ApiErrorCode.INVALID_MANIFEST) from None

    if request.generation.mode not in GENERATION_MODES:
        raise ApiError(ApiErrorCode.INVALID_MANIFEST)
    if any(name not in specs for name in request.specifications):
        raise ApiError(ApiErrorCode.INVALID_MANIFEST)
    if any(name not in policies for name in request.policies):
        raise ApiError(ApiErrorCode.INVALID_MANIFEST)

    selected_names = set(request.specifications)
    policy_names = set(request.policies)
    ordered_specs = tuple(name for name in specs if name in selected_names)
    ordered_policies = [name for name in policies if name in policy_names]

    document: dict[str, object] = {
        "schema": SCHEMA,
        "schema_version": SCHEMA_VERSION,
        "workflow": request.workflow,
        "selected_specs": [
            {
                "name": name,
                "spec_hash": _hash_for_spec(
                    name,
                    specs[name],
                    request.generation,
                ),
            }
            for name in ordered_specs
        ],
        "seeds": list(request.seeds),
        "policies": ordered_policies,
        "generation": request.generation.model_dump(mode="python"),
        "simulation": request.simulation.model_dump(mode="python"),
        "output": str(output),
    }

    try:
        return validate_experiment_manifest(document)
    except (OSError, TypeError, ValueError) as error:
        raise ApiError(ApiErrorCode.INVALID_MANIFEST) from error
