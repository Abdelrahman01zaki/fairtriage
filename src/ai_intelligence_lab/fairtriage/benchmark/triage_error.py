"""How much does a wrong START category change the triage-versus-FIFO gap?

The generated scenario holds the true category of every casualty. Here each
casualty is observed with invented reading errors and START classifies what
was observed. Triage runs on those observed categories. First come first
served ignores categories, so it runs on the original scenario. Both runs are
measured against the TRUE categories, by casualty id.

The error rates are assumptions, not field data. A result says how sensitive
the comparison is to a made-up error rate, nothing more.
"""

import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import replace

from ai_intelligence_lab.fairtriage.benchmark.grid import (
    FIRST_COME,
    TRIAGE,
    grid_policies,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
)
from ai_intelligence_lab.fairtriage.triage.start import classify
from ai_intelligence_lab.fairtriage.triage.synthetic import assessment_for, observe


def misread_incident(incident: Incident, error_rate: float, seed: int) -> Incident:
    """The incident with every category replaced by what START got from errors."""
    rng = random.Random(f"{seed}:triage-noise")
    seen = []
    for casualty in incident.casualties:
        truth = assessment_for(casualty.category, rng)
        category = classify(observe(truth, rng, error_rate)).category
        seen.append(replace(casualty, category=category))
    return replace(incident, casualties=tuple(seen))


def confusion(
    true: Incident, seen: Incident
) -> Counter[tuple[TriageCategory, TriageCategory]]:
    """How many casualties had each (true, observed) pair of categories."""
    return Counter(
        (a.category, b.category)
        for a, b in zip(true.casualties, seen.casualties, strict=True)
    )


def red_served_fraction(true: Incident, result: SimulationResult) -> float | None:
    """Share of truly RED casualties that were transported, None if none are RED."""
    red = {c.id for c in true.casualties if c.category is TriageCategory.RED}
    if not red:
        return None
    served = {t.casualty_id for t in result.transports}
    return len(red & served) / len(red)


def _run(scenario: Scenario, policy: Policy, spec: ScenarioSpec) -> SimulationResult:
    return simulate(
        scenario,
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        stay_minutes=spec.stay_minutes,
    )


def triage_minus_fifo(spec: ScenarioSpec, seed: int, error_rate: float) -> float | None:
    """Share of true RED served under triage minus under FIFO, one seed."""
    scenario = generate_scenario(spec, seed=seed)
    seen = replace(
        scenario, incident=misread_incident(scenario.incident, error_rate, seed)
    )
    policies = grid_policies()
    triage = red_served_fraction(scenario.incident, _run(seen, policies[TRIAGE], spec))
    fifo = red_served_fraction(
        scenario.incident, _run(scenario, policies[FIRST_COME], spec)
    )
    if triage is None or fifo is None:
        return None
    return triage - fifo


def sweep(spec: ScenarioSpec, seeds: Iterable[int], error_rate: float) -> list[float]:
    """The differences for every seed that has a RED casualty."""
    values = (triage_minus_fifo(spec, seed, error_rate) for seed in seeds)
    return [value for value in values if value is not None]
