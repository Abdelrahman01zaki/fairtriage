"""Separate under-triage from over-triage in the triage error experiment.

Under-triage: a casualty is seen as less urgent than the truth. Over-triage:
seen as more urgent. The noise is the one of ``triage_error`` drawn in the
same order. A casualty whose error goes the other way keeps its true category,
so the two directions can be compared on the same draws.

The error rates are assumptions, not field data.
"""

from collections.abc import Iterable
from dataclasses import replace

from ai_intelligence_lab.fairtriage.benchmark.grid import (
    FIRST_COME,
    TRIAGE,
    grid_policies,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.triage_error import (
    misread_incident,
    red_served_fraction,
)
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
)

DIRECTIONS = ("both", "under", "over")


def directed_incident(
    true: Incident, error_rate: float, seed: int, direction: str
) -> Incident:
    """The misread incident, keeping only errors that go in ``direction``."""
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {DIRECTIONS}")
    seen = misread_incident(true, error_rate, seed)
    if direction == "both":
        return seen
    kept = []
    for real, observed in zip(true.casualties, seen.casualties, strict=True):
        shift = observed.category.urgency - real.category.urgency
        keep = shift > 0 if direction == "under" else shift < 0
        kept.append(observed if keep else real)
    return replace(seen, casualties=tuple(kept))


def _simulate(
    scenario: Scenario, policy: Policy, spec: ScenarioSpec
) -> SimulationResult:
    return simulate(
        scenario,
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        stay_minutes=spec.stay_minutes,
    )


def triage_minus_fifo_directed(
    spec: ScenarioSpec, seed: int, error_rate: float, direction: str
) -> float | None:
    """True-RED share served under triage minus under FIFO, one seed."""
    scenario = generate_scenario(spec, seed=seed)
    incident = directed_incident(scenario.incident, error_rate, seed, direction)
    seen = replace(scenario, incident=incident)
    policies = grid_policies()
    triage = red_served_fraction(
        scenario.incident, _simulate(seen, policies[TRIAGE], spec)
    )
    fifo = red_served_fraction(
        scenario.incident, _simulate(scenario, policies[FIRST_COME], spec)
    )
    if triage is None or fifo is None:
        return None
    return triage - fifo


def sweep_directed(
    spec: ScenarioSpec, seeds: Iterable[int], error_rate: float, direction: str
) -> list[float]:
    """The differences for every seed that has a RED casualty."""
    values = (
        triage_minus_fifo_directed(spec, seed, error_rate, direction) for seed in seeds
    )
    return [value for value in values if value is not None]
