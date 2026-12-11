"""Run Greedy and FairWait on one generated scenario and retain both results."""

from __future__ import annotations

import hashlib
import json
import math
import platform
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Generic, Literal, TypeVar

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.allocation.model import Allocator
from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.records import (
    RunRecord,
    spec_hash,
    to_json_dict,
)
from ai_intelligence_lab.fairtriage.benchmark.runner import (
    DEFAULT_HORIZON,
    record_simulation,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    fixed_quota_generation_metadata,
    generate_scenario,
    generate_scenario_for_experiment,
    normalize_fixed_quotas,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.repositioning import (
    Repositioning,
    adaptive,
    return_to_base,
    stay_at_hospital,
)
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
)
from ai_intelligence_lab.fairtriage.transport.fair_wait import FairWaitAllocator
from ai_intelligence_lab.fairtriage.transport.priority import (
    PriorityRule,
    by_urgency,
    fifo,
)

PAIRED_RUN_SIDECAR_SCHEMA = "fairtriage.paired-run"
PAIRED_RUN_SIDECAR_VERSION = 1

MetricStatus = Literal["measured", "unavailable", "invalid"]


@dataclass(frozen=True, slots=True)
class MetricObservation:
    """A finite measurement or an explicit unavailable/invalid observation."""

    status: MetricStatus
    value: float | None
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in ("measured", "unavailable", "invalid"):
            raise ValueError("unknown metric observation status")
        if self.status == "measured":
            if (
                isinstance(self.value, bool)
                or not isinstance(self.value, (int, float))
                or not is_finite_number(self.value)
                or self.reason is not None
            ):
                raise ValueError("a measured value must be finite and have no reason")
            object.__setattr__(self, "value", float(self.value))
        elif self.value is not None or not self.reason:
            raise ValueError(
                "an unavailable or invalid value needs a reason and no numeric value"
            )

    @classmethod
    def from_value(
        cls, value: object, *, missing_reason: str
    ) -> MetricObservation:
        if value is None:
            return cls("unavailable", None, missing_reason)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return cls("invalid", None, "value_is_not_numeric")
        try:
            converted = float(value)
        except OverflowError:
            return cls("invalid", None, "value_is_not_finite")
        if not math.isfinite(converted):
            return cls("invalid", None, "value_is_not_finite")
        return cls("measured", converted)

    def to_json_dict(self) -> dict[str, object]:
        return {"status": self.status, "value": self.value, "reason": self.reason}


_CallbackT = TypeVar("_CallbackT", bound=Callable[..., object])


@dataclass(frozen=True, slots=True)
class CallbackPair(Generic[_CallbackT]):
    """Independent callbacks with a shared, declared configuration identity."""

    control: _CallbackT
    fair_wait: _CallbackT
    reference: Callable[..., object]
    configuration_id: str
    configuration_status: Literal["identified", "provided"]


@dataclass(frozen=True, slots=True)
class PolicyRun:
    """Raw simulation and established record for one arm of the pair."""

    policy_name: str
    allocator_id: str
    allocator_parameters: tuple[tuple[str, object], ...] | None
    result: SimulationResult
    record: RunRecord
    runtime_seconds: MetricObservation
    hospital_leg_travel_minutes: MetricObservation
    hospital_leg_travel_by_casualty: tuple[tuple[str, MetricObservation], ...]


@dataclass(frozen=True, slots=True)
class PairedRunResult:
    """Both allocator runs against the same immutable scenario instance."""

    spec_name: str
    spec: ScenarioSpec
    seed: int
    spec_hash: str
    scenario: Scenario
    priority_callbacks: CallbackPair[PriorityRule]
    repositioning_callbacks: CallbackPair[Repositioning]
    horizon: float
    source_revision: str | None
    execution_order: tuple[str, str]
    greedy: PolicyRun
    fair_wait: PolicyRun
    fixed_quotas: FixedQuotaConfig | None = None

    @property
    def priority(self) -> PriorityRule:
        """The control arm's shared priority-rule callback."""
        return self.priority_callbacks.control

    @property
    def repositioning(self) -> Repositioning:
        """The control arm's shared repositioning callback."""
        return self.repositioning_callbacks.control


def _callable_reference(callback: object) -> dict[str, object]:
    module = getattr(callback, "__module__", None)
    qualified_name = getattr(callback, "__qualname__", None)
    if isinstance(module, str) and isinstance(qualified_name, str):
        return {
            "status": "identified",
            "value": f"{module}:{qualified_name}",
            "reason": None,
        }
    return {
        "status": "unavailable",
        "value": None,
        "reason": "callable has no module and qualified name",
    }


def _factory_callback(
    factory: Callable[[], tuple[_CallbackT, str]], name: str, arm: str
) -> tuple[_CallbackT, str]:
    try:
        produced = factory()
    except Exception as error:
        raise ValueError(
            f"{name}_factory failed while preparing the {arm} policy arm"
        ) from error
    if not isinstance(produced, tuple) or len(produced) != 2:
        raise ValueError(
            f"{name}_factory must return (callback, configuration_id) "
            f"for the {arm} arm"
        )
    callback, configuration_id = produced
    if not callable(callback):
        raise ValueError(f"{name}_factory must return a callable for the {arm} arm")
    if not isinstance(configuration_id, str) or not configuration_id.strip():
        raise ValueError(
            f"{name}_factory must return a non-empty configuration_id "
            f"for the {arm} arm"
        )
    return callback, configuration_id


def _resolve_callback_pair(
    callback: _CallbackT,
    factory: Callable[[], tuple[_CallbackT, str]] | None,
    *,
    default_callback: _CallbackT,
    stateless_callbacks: tuple[_CallbackT, ...],
    name: str,
) -> CallbackPair[_CallbackT]:
    if factory is None:
        if not any(callback is allowed for allowed in stateless_callbacks):
            raise ValueError(
                f"custom {name} callbacks require an explicit {name}_factory"
            )
        reference = _callable_reference(callback)
        configuration_id = reference["value"]
        if reference["status"] != "identified" or not isinstance(
            configuration_id, str
        ):
            raise ValueError(f"the built-in {name} callback has no stable identity")
        return CallbackPair(
            callback,
            callback,
            callback,
            configuration_id,
            "identified",
        )

    if callback is not default_callback:
        raise ValueError(
            f"pass either the built-in {name} callback or {name}_factory, not both"
        )
    if not callable(factory):
        raise ValueError(f"{name}_factory must be callable")
    control, control_id = _factory_callback(factory, name, "Greedy")
    fair_wait, fair_wait_id = _factory_callback(factory, name, "FairWait")
    if control_id != fair_wait_id:
        raise ValueError(
            f"{name}_factory returned different configuration_ids for the two arms"
        )
    if control is fair_wait:
        raise ValueError(
            f"{name}_factory must return independent callback instances for each arm"
        )
    if type(control) is not type(fair_wait):
        raise ValueError(
            f"{name}_factory returned different callback implementations "
            "for the two arms"
        )
    control_reference = _callable_reference(control)
    fair_wait_reference = _callable_reference(fair_wait)
    if (
        control_reference["status"] == "identified"
        and fair_wait_reference["status"] == "identified"
        and control_reference["value"] != fair_wait_reference["value"]
    ):
        raise ValueError(
            f"{name}_factory returned different callback implementations "
            "for the two arms"
        )
    return CallbackPair(
        control,
        fair_wait,
        factory,
        control_id,
        "provided",
    )


def _record_missing_metrics(record: RunRecord) -> list[dict[str, object]]:
    missing: list[dict[str, object]] = []
    category_rows = {item.category: item for item in record.categories}
    horizon_rows = {item.category: item for item in record.horizon_waits}
    for category in TriageCategory:
        item = category_rows.get(category)
        if item is None:
            names = (
                "served_fraction",
                "mean_wait",
                "median_wait",
                "worst_wait",
                "transported_gini",
                "mean_to_hospital",
                "worst_to_hospital",
                "horizon_mean_wait",
                "horizon_gini",
            )
            missing.extend(
                {
                    "category": category.name,
                    "metric": name,
                    "status": "unavailable",
                    "value": None,
                    "reason": "category_absent_from_scenario",
                }
                for name in names
            )
            continue

        transported = item.transported
        category_values = (
            ("served_fraction", item.served_fraction, "zero_casualty_denominator"),
            ("mean_wait", item.mean_wait, "no_transported_casualties"),
            ("median_wait", item.median_wait, "no_transported_casualties"),
            ("worst_wait", item.worst_wait, "no_transported_casualties"),
            (
                "transported_gini",
                item.gini,
                "fewer_than_two_transported_casualties"
                if transported < 2
                else "metric_not_recorded",
            ),
            (
                "mean_to_hospital",
                item.mean_to_hospital,
                "no_transported_casualties",
            ),
            (
                "worst_to_hospital",
                item.worst_to_hospital,
                "no_transported_casualties",
            ),
        )
        for name, value, reason in category_values:
            if value is None:
                missing.append(
                    {
                        "category": category.name,
                        "metric": name,
                        "status": "unavailable",
                        "value": None,
                        "reason": reason,
                    }
                )

        horizon = horizon_rows.get(category)
        if horizon is None:
            horizon_values = (
                ("horizon_mean_wait", "horizon_metric_not_recorded"),
                ("horizon_gini", "horizon_metric_not_recorded"),
            )
        else:
            horizon_values = (
                (
                    "horizon_mean_wait",
                    None
                    if horizon.mean_wait is not None
                    else "horizon_wait_not_recorded",
                ),
                (
                    "horizon_gini",
                    None
                    if horizon.gini is not None
                    else (
                        "fewer_than_two_casualties"
                        if horizon.count < 2
                        else "metric_not_recorded"
                    ),
                ),
            )
        for name, reason in horizon_values:
            if reason is not None:
                missing.append(
                    {
                        "category": category.name,
                        "metric": name,
                        "status": "unavailable",
                        "value": None,
                        "reason": reason,
                    }
                )
    return missing


def _hospital_leg_observations(
    result: SimulationResult,
) -> tuple[MetricObservation, tuple[tuple[str, MetricObservation], ...]]:
    by_casualty = tuple(
        (
            transport.casualty_id,
            MetricObservation.from_value(
                transport.delivered_at - transport.picked_up_at,
                missing_reason="transport_timestamp_not_recorded",
            ),
        )
        for transport in result.transports
    )
    if any(item.status != "measured" for _, item in by_casualty):
        return (
            MetricObservation("invalid", None, "invalid_hospital_leg_observation"),
            by_casualty,
        )
    try:
        total = math.fsum(
            item.value for _, item in by_casualty if item.value is not None
        )
    except OverflowError:
        return (
            MetricObservation("invalid", None, "hospital_leg_total_overflow"),
            by_casualty,
        )
    return (
        MetricObservation.from_value(total, missing_reason="no_transports"),
        by_casualty,
    )


def _run_policy(
    *,
    scenario: Scenario,
    spec: ScenarioSpec,
    spec_name: str,
    seed: int,
    horizon: float,
    priority: PriorityRule,
    repositioning: Repositioning,
    policy_name: str,
    allocator: Allocator | FairWaitAllocator,
    allocator_id: str,
    allocator_parameters: tuple[tuple[str, object], ...] | None,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> PolicyRun:
    started = time.perf_counter()
    result = simulate(
        scenario,
        allocator=allocator,
        repositioning=repositioning,
        priority=priority,
        stay_minutes=spec.stay_minutes,
    )
    elapsed = time.perf_counter() - started
    runtime = (
        MetricObservation("invalid", None, "negative_elapsed_time")
        if elapsed < 0
        else MetricObservation.from_value(
            elapsed, missing_reason="simulation_runtime_not_recorded"
        )
    )
    record = record_simulation(
        spec_name,
        spec,
        seed,
        policy_name,
        scenario,
        result,
        horizon=horizon,
        fixed_quotas=fixed_quotas,
    )
    travel_total, travel_by_casualty = _hospital_leg_observations(result)
    return PolicyRun(
        policy_name,
        allocator_id,
        allocator_parameters,
        result,
        record,
        runtime,
        travel_total,
        travel_by_casualty,
    )


def run_paired(
    spec_name: str,
    spec: ScenarioSpec,
    seed: int,
    *,
    priority: PriorityRule = by_urgency,
    repositioning: Repositioning = return_to_base,
    priority_factory: Callable[[], tuple[PriorityRule, str]] | None = None,
    repositioning_factory: Callable[[], tuple[Repositioning, str]] | None = None,
    horizon: float = DEFAULT_HORIZON,
    source_revision: str | None = None,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> PairedRunResult:
    """Run Greedy and FairWait on one generated scenario and shared settings.

    Runtime covers each ``simulate`` call only; it excludes scenario generation,
    metric extraction, and sidecar serialization. Greedy runs first, so these
    timings are measurements for recording, not a controlled performance study.

    Direct callbacks are limited to the built-in stateless rules. Custom rules
    must use a factory returning ``(fresh_callback, configuration_id)``. The
    factory is called once per arm; it must return fresh callbacks with
    equivalent behavior, the same stable configuration ID, and no mutable state
    shared across instances. The ID is the caller's attestation of equivalence;
    hidden closure state cannot be proven independent by introspection.
    """
    if not isinstance(spec_name, str) or not spec_name:
        raise ValueError("spec_name must be a non-empty string")
    if not isinstance(spec, ScenarioSpec):
        raise ValueError("spec must be a ScenarioSpec")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if (
        isinstance(horizon, bool)
        or not isinstance(horizon, (int, float))
        or not is_finite_number(horizon)
        or horizon <= 0
    ):
        raise ValueError("horizon must be a finite time above zero")
    if not callable(priority) or not callable(repositioning):
        raise ValueError("priority and repositioning must be callable")
    if source_revision is not None and (
        not isinstance(source_revision, str) or not source_revision
    ):
        raise ValueError("source_revision must be a non-empty string when supplied")

    normalized_fixed_quotas = (
        normalize_fixed_quotas(spec, fixed_quotas)
        if fixed_quotas is not None
        else None
    )

    priority_callbacks = _resolve_callback_pair(
        priority,
        priority_factory,
        default_callback=by_urgency,
        stateless_callbacks=(by_urgency, fifo),
        name="priority",
    )
    repositioning_callbacks = _resolve_callback_pair(
        repositioning,
        repositioning_factory,
        default_callback=return_to_base,
        stateless_callbacks=(return_to_base, stay_at_hospital, adaptive),
        name="repositioning",
    )

    scenario = generate_scenario_for_experiment(
        spec,
        seed=seed,
        fixed_quotas=normalized_fixed_quotas,
        probabilistic_generator=generate_scenario,
    )
    scenario_hash = spec_hash(spec, fixed_quotas=normalized_fixed_quotas)
    fair_wait_allocator = FairWaitAllocator()
    greedy_id = f"{greedy_allocate.__module__}:{greedy_allocate.__qualname__}"

    greedy = _run_policy(
        scenario=scenario,
        spec=spec,
        spec_name=spec_name,
        seed=seed,
        horizon=horizon,
        priority=priority_callbacks.control,
        repositioning=repositioning_callbacks.control,
        policy_name="greedy",
        allocator=greedy_allocate,
        allocator_id=greedy_id,
        allocator_parameters=None,
        fixed_quotas=normalized_fixed_quotas,
    )
    fair_wait = _run_policy(
        scenario=scenario,
        spec=spec,
        spec_name=spec_name,
        seed=seed,
        horizon=horizon,
        priority=priority_callbacks.fair_wait,
        repositioning=repositioning_callbacks.fair_wait,
        policy_name="fair_wait",
        allocator=fair_wait_allocator,
        allocator_id=fair_wait_allocator.allocator_id,
        allocator_parameters=fair_wait_allocator.spec.parameters,
        fixed_quotas=normalized_fixed_quotas,
    )
    return PairedRunResult(
        spec_name,
        spec,
        seed,
        scenario_hash,
        scenario,
        priority_callbacks,
        repositioning_callbacks,
        float(horizon),
        source_revision,
        (greedy.policy_name, fair_wait.policy_name),
        greedy,
        fair_wait,
        normalized_fixed_quotas,
    )


def _parameter_metadata(
    parameters: tuple[tuple[str, object], ...] | None,
) -> dict[str, object]:
    if parameters is None:
        return {
            "status": "not_applicable",
            "value": None,
            "reason": "legacy allocator exposes no parameter specification",
        }
    return {"status": "available", "value": dict(parameters), "reason": None}


def _callback_setting(callbacks: CallbackPair[_CallbackT]) -> dict[str, object]:
    return {
        "reference": _callable_reference(callbacks.reference),
        "configuration": {
            "status": callbacks.configuration_status,
            "value": callbacks.configuration_id,
            "reason": (
                None
                if callbacks.configuration_status == "identified"
                else "caller-supplied ID; factory equivalence is caller-attested"
            ),
        },
    }


def _policy_sidecar(run: PolicyRun) -> dict[str, object]:
    return {
        "policy_name": run.policy_name,
        "allocator": {
            "id": run.allocator_id,
            "parameters": _parameter_metadata(run.allocator_parameters),
        },
        "runtime_seconds": run.runtime_seconds.to_json_dict(),
        "hospital_leg_travel_minutes": run.hospital_leg_travel_minutes.to_json_dict(),
        "hospital_leg_travel_by_casualty": [
            {
                "casualty_id": casualty_id,
                **observation.to_json_dict(),
            }
            for casualty_id, observation in run.hospital_leg_travel_by_casualty
        ],
        "run_record": to_json_dict(run.record),
        "missing_metrics": _record_missing_metrics(run.record),
    }


def paired_sidecar_dict(pair: PairedRunResult) -> dict[str, object]:
    """Return a versioned JSON-ready sidecar without changing RunRecord."""
    identity = json.dumps(
        {
            "spec_name": pair.spec_name,
            "spec_hash": pair.spec_hash,
            "seed": pair.seed,
        },
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return {
        "schema": PAIRED_RUN_SIDECAR_SCHEMA,
        "schema_version": PAIRED_RUN_SIDECAR_VERSION,
        "pair_id": hashlib.sha256(identity.encode("utf-8")).hexdigest(),
        "scenario": {
            "spec_name": pair.spec_name,
            "spec_hash": pair.spec_hash,
            "seed": pair.seed,
        },
        "shared_settings": {
            "scenario_generation": fixed_quota_generation_metadata(
                pair.spec,
                pair.seed,
                fixed_quotas=pair.fixed_quotas,
            ),
            "priority_rule": _callback_setting(pair.priority_callbacks),
            "repositioning_rule": _callback_setting(
                pair.repositioning_callbacks
            ),
            "horizon_minutes": pair.horizon,
            "stay_minutes": pair.spec.stay_minutes,
            "trace": False,
        },
        "execution_order": list(pair.execution_order),
        "timing_scope": (
            "simulate() call only; excludes scenario generation, metric extraction, "
            "and sidecar serialization"
        ),
        "provenance": {
            "source_revision": {
                "status": (
                    "provided"
                    if pair.source_revision is not None
                    else "unavailable"
                ),
                "value": pair.source_revision,
                "reason": None
                if pair.source_revision is not None
                else "source revision was not supplied by the caller",
            },
            "python_version": platform.python_version(),
            "platform": platform.platform(),
        },
        "policies": [
            _policy_sidecar(pair.greedy),
            _policy_sidecar(pair.fair_wait),
        ],
    }


def paired_sidecar_json(pair: PairedRunResult) -> str:
    """Serialize one sidecar as canonical compact JSON (without a newline)."""
    return json.dumps(
        paired_sidecar_dict(pair),
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def write_paired_sidecar(path: Path, pair: PairedRunResult) -> None:
    """Write one canonical JSONL sidecar row without overwriting an existing file."""
    line = paired_sidecar_json(pair)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(line + "\n")
