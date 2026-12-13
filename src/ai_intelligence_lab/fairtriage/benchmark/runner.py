"""Run one or many (spec, seed, policy) combinations and collect RunRecords.

Each run is a pure function of (spec, seed, policy): same inputs, same
record. That is what will let a later version resume, cache or parallelize
runs without changing this module.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import cast

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    RunRecord,
    spec_hash,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    fairness_report,
    horizon_fairness,
)
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    FixedQuotaConfig,
    ScenarioSpec,
    generate_scenario_for_experiment,
    normalize_fixed_quotas,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
)

# Margin above the largest report_window planned for benchmark cells
# (480 minutes), plus travel time, so a casualty is never reported
# after the horizon used to measure total waiting time.
DEFAULT_HORIZON = 1500.0


def record_simulation(
    spec_name: str,
    spec: ScenarioSpec,
    seed: int,
    policy_name: str,
    scenario: Scenario,
    result: SimulationResult,
    *,
    horizon: float,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> RunRecord:
    """Build the established record from an already-run scenario and result."""
    report = fairness_report(scenario.incident, result)
    horizon_report = horizon_fairness(scenario.incident, result, horizon)
    return RunRecord(
        SCHEMA_VERSION,
        spec_name,
        spec_hash(spec, fixed_quotas=fixed_quotas),
        seed,
        policy_name,
        len(result.transports),
        len(result.unserved),
        result.end_time,
        report.categories,
        horizon_report,
        horizon,
    )


def run_once(
    spec_name: str,
    spec: ScenarioSpec,
    seed: int,
    policy: Policy,
    *,
    horizon: float = DEFAULT_HORIZON,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
) -> RunRecord:
    """Generate one scenario and run one policy on it."""
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be a non-negative integer")
    if (
        isinstance(horizon, bool)
        or not isinstance(horizon, (int, float))
        or not is_finite_number(horizon)
        or horizon <= 0
    ):
        raise ValueError("horizon must be a finite time above zero")
    normalized_quotas = (
        normalize_fixed_quotas(spec, fixed_quotas) if fixed_quotas is not None else None
    )
    scenario = generate_scenario_for_experiment(
        spec,
        seed=seed,
        fixed_quotas=normalized_quotas,
    )
    result = simulate(
        scenario,
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        stay_minutes=spec.stay_minutes,
    )
    return record_simulation(
        spec_name,
        spec,
        seed,
        policy.name,
        scenario,
        result,
        horizon=horizon,
        fixed_quotas=normalized_quotas,
    )


@dataclass(frozen=True, slots=True)
class Experiment:
    """Every (spec, seed, policy) combination to run.

    ``specs`` names each spec, so the name becomes the stratum later when
    results are grouped for statistics (for example "beds_1", "beds_2").
    """

    specs: Mapping[str, ScenarioSpec]
    seeds: tuple[int, ...]
    policies: Mapping[str, Policy]

    def __post_init__(self) -> None:
        if not self.specs:
            raise ValueError("an experiment needs at least one spec")
        if not self.seeds:
            raise ValueError("an experiment needs at least one seed")
        if not self.policies:
            raise ValueError("an experiment needs at least one policy")
        seeds = tuple(self.seeds)
        for seed in seeds:
            if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
                raise ValueError("experiment seeds must be non-negative integers")
        object.__setattr__(self, "specs", MappingProxyType(dict(self.specs)))
        object.__setattr__(self, "seeds", seeds)
        object.__setattr__(self, "policies", MappingProxyType(dict(self.policies)))


def run_experiment(
    experiment: Experiment,
    *,
    horizon: float = DEFAULT_HORIZON,
    fixed_quotas: Mapping[TriageCategory, int]
    | FixedQuotaConfig
    | Mapping[str, Mapping[TriageCategory, int] | FixedQuotaConfig]
    | None = None,
) -> tuple[RunRecord, ...]:
    """Every record of ``experiment``, in spec, then seed, then policy order."""
    records: list[RunRecord] = []
    for spec_name, spec in experiment.specs.items():
        spec_fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = (
            cast(
                Mapping[TriageCategory, int] | FixedQuotaConfig | None,
                fixed_quotas,
            )
        )
        if (
            fixed_quotas is not None
            and isinstance(fixed_quotas, Mapping)
            and not isinstance(fixed_quotas, FixedQuotaConfig)
        ):
            keys = tuple(fixed_quotas)
            if keys and all(isinstance(key, str) for key in keys):
                quotas_by_spec = cast(
                    Mapping[str, Mapping[TriageCategory, int] | FixedQuotaConfig],
                    fixed_quotas,
                )
                if spec_name not in quotas_by_spec:
                    raise ValueError(
                        f"missing fixed quotas for participating spec {spec_name!r}"
                    )
                spec_fixed_quotas = quotas_by_spec[spec_name]
            elif all(isinstance(key, TriageCategory) for key in keys):
                spec_fixed_quotas = cast(Mapping[TriageCategory, int], fixed_quotas)
            else:
                raise ValueError("fixed quotas must use category or spec-name keys")
        normalized_quotas = (
            normalize_fixed_quotas(spec, spec_fixed_quotas)
            if spec_fixed_quotas is not None
            else None
        )
        for seed in experiment.seeds:
            for policy in experiment.policies.values():
                records.append(
                    run_once(
                        spec_name,
                        spec,
                        seed,
                        policy,
                        horizon=horizon,
                        fixed_quotas=normalized_quotas,
                    )
                )
    return tuple(records)
