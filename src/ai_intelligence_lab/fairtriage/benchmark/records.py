"""One flat, JSON-serializable row per (spec name, seed, policy) run.

A row identifies the spec it came from by name and by a hash of its exact
content, so a renamed spec and a changed spec are both visible later. Adding
a metric means adding a field with a default: existing records stay valid.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    CategoryFairness,
    HorizonWaits,
)
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    normalize_fixed_quotas,
)

SCHEMA_VERSION = 1


def _require_strict_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_non_negative_int(value: object, name: str) -> int:
    integer = _require_strict_int(value, name)
    if integer < 0:
        raise ValueError(f"{name} cannot be negative")
    return integer


def _require_finite_non_negative(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number of zero or more")
    if not is_finite_number(value) or value < 0:
        raise ValueError(f"{name} must be a finite real number of zero or more")
    return float(value)


def generation_manifest(
    spec_name: str,
    spec: ScenarioSpec,
    seed: int,
    *,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> dict[str, object]:
    """Return deterministic JSON-ready standalone generation provenance."""
    config = (
        normalize_fixed_quotas(spec, fixed_quotas)
        if fixed_quotas is not None
        else None
    )
    return {
        "schema": "fairtriage.generation-manifest",
        "schema_version": 1,
        "spec_name": spec_name,
        "spec_hash": spec_hash(spec, fixed_quotas=config),
        "seed": seed,
        "generation": (
            {
                "mode": "fixed_quota",
                "quotas": config.as_dict(),
                "random_streams": {
                    "category": f"{seed}:fixed-quota-categories",
                    "details": f"{seed}:fixed-quota-details",
                    "needs": f"{seed}:needs",
                },
                "generator": "ai_intelligence_lab.fairtriage.scenarios.generator",
            }
            if config is not None
            else {
                "mode": "probabilistic",
                "quotas": None,
                "random_streams": {
                    "main": str(seed),
                    "needs": f"{seed}:needs",
                },
                "generator": "ai_intelligence_lab.fairtriage.scenarios.generator",
            }
        ),
    }


def generation_manifest_json(manifest: dict[str, object]) -> str:
    """Serialize a generation manifest canonically without writing a file."""
    return json.dumps(manifest, sort_keys=True, separators=(",", ":"), allow_nan=False)


def spec_hash(
    spec: ScenarioSpec,
    *,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> str:
    """A stable id for a spec's content, independent of field or weight order."""
    payload = {
        "casualties": spec.casualties,
        "hospitals": spec.hospitals,
        "beds_per_hospital": spec.beds_per_hospital,
        "ambulances": spec.ambulances,
        "junctions": spec.junctions,
        "extra_roads": spec.extra_roads,
        "report_window": spec.report_window,
        "special_hospitals": spec.special_hospitals,
        "special_need_share": spec.special_need_share,
        "category_weights": sorted(
            [category.name, weight] for category, weight in spec.category_weights
        ),
    }
    # Added only when set, so every hash made before the field existed is kept.
    if spec.stay_minutes is not None:
        payload["stay_minutes"] = spec.stay_minutes
    if fixed_quotas is not None:
        config = normalize_fixed_quotas(spec, fixed_quotas)
        payload["fixed_quotas"] = config.as_dict()
    canonical = json.dumps(payload, sort_keys=True, allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class RunRecord:
    """Everything measured from one simulation run, flat enough to store as a row."""

    schema_version: int
    spec_name: str
    spec_hash: str
    seed: int
    policy_name: str
    served: int
    unserved_total: int
    end_time: float
    categories: tuple[CategoryFairness, ...]
    horizon_waits: tuple[HorizonWaits, ...] = ()
    # Minutes at which horizon_waits stopped the clock; 0.0 means not recorded.
    horizon: float = 0.0

    def __post_init__(self) -> None:
        version = _require_strict_int(self.schema_version, "schema_version")
        if version != SCHEMA_VERSION:
            raise ValueError(f"unknown schema_version {self.schema_version}")
        for name in ("spec_name", "spec_hash", "policy_name"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"a run record needs a {name}")
        _require_non_negative_int(self.seed, "seed")
        _require_non_negative_int(self.served, "served")
        _require_non_negative_int(self.unserved_total, "unserved_total")
        _require_finite_non_negative(self.end_time, "end_time")
        _require_finite_non_negative(self.horizon, "horizon")
        if isinstance(self.categories, (str, bytes)):
            raise ValueError("categories must be a sequence of CategoryFairness")
        categories = tuple(self.categories)
        if not all(isinstance(item, CategoryFairness) for item in categories):
            raise ValueError("categories must contain CategoryFairness instances")
        if isinstance(self.horizon_waits, (str, bytes)):
            raise ValueError("horizon_waits must be a sequence of HorizonWaits")
        horizon_waits = tuple(self.horizon_waits)
        if not all(isinstance(item, HorizonWaits) for item in horizon_waits):
            raise ValueError("horizon_waits must contain HorizonWaits instances")
        object.__setattr__(self, "categories", categories)
        object.__setattr__(self, "horizon_waits", horizon_waits)


def to_json_dict(record: RunRecord) -> dict[str, object]:
    """``record`` as plain dicts, lists and primitives: ``json.dumps``-ready."""
    return {
        "schema_version": record.schema_version,
        "spec_name": record.spec_name,
        "spec_hash": record.spec_hash,
        "seed": record.seed,
        "policy_name": record.policy_name,
        "served": record.served,
        "unserved_total": record.unserved_total,
        "end_time": record.end_time,
        "categories": [
            {
                "category": item.category.name,
                "transported": item.transported,
                "unserved": item.unserved,
                "mean_wait": item.mean_wait,
                "median_wait": item.median_wait,
                "worst_wait": item.worst_wait,
                "gini": item.gini,
                "mean_to_hospital": item.mean_to_hospital,
                "worst_to_hospital": item.worst_to_hospital,
            }
            for item in record.categories
        ],
        "horizon_waits": [
            {
                "category": item.category.name,
                "count": item.count,
                "mean_wait": item.mean_wait,
                "gini": item.gini,
            }
            for item in record.horizon_waits
        ],
        "horizon": record.horizon,
    }
