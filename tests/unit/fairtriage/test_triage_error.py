import pytest

from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    category_served_fraction,
)
from ai_intelligence_lab.fairtriage.benchmark.grid import (
    FIRST_COME,
    TRIAGE,
    grid_policies,
)
from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
from ai_intelligence_lab.fairtriage.benchmark.triage_error import (
    confusion,
    misread_incident,
    triage_minus_fifo,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)

SPEC = ScenarioSpec(beds_per_hospital=1, ambulances=2, report_window=60.0)


def test_zero_error_rate_keeps_every_category() -> None:
    for seed in range(1, 11):
        incident = generate_scenario(SPEC, seed=seed).incident
        assert misread_incident(incident, 0.0, seed) == incident


def test_misreading_is_repeatable() -> None:
    incident = generate_scenario(SPEC, seed=3).incident
    assert misread_incident(incident, 0.3, 3) == misread_incident(incident, 0.3, 3)


def test_full_error_rate_changes_some_category() -> None:
    changed = 0
    for seed in range(1, 11):
        incident = generate_scenario(SPEC, seed=seed).incident
        seen = misread_incident(incident, 1.0, seed)
        changed += sum(
            a.category is not b.category
            for a, b in zip(incident.casualties, seen.casualties, strict=True)
        )
    assert changed > 0


def test_confusion_counts_every_casualty() -> None:
    incident = generate_scenario(SPEC, seed=4).incident
    seen = misread_incident(incident, 0.4, 4)
    assert sum(confusion(incident, seen).values()) == len(incident.casualties)


def test_zero_error_rate_matches_the_benchmark_metric() -> None:
    policies = grid_policies()
    red = category_served_fraction(TriageCategory.RED)
    for seed in range(1, 16):
        triage = red(run_once("c", SPEC, seed, policies[TRIAGE]))
        fifo = red(run_once("c", SPEC, seed, policies[FIRST_COME]))
        mine = triage_minus_fifo(SPEC, seed, 0.0)
        if triage is None or fifo is None:
            assert mine is None
        else:
            assert mine == pytest.approx(triage - fifo)
