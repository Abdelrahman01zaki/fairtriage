import pytest

from ai_intelligence_lab.fairtriage.benchmark.triage_error import (
    misread_incident,
    triage_minus_fifo,
)
from ai_intelligence_lab.fairtriage.benchmark.triage_error_split import (
    directed_incident,
    triage_minus_fifo_directed,
)
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)

SPEC = ScenarioSpec(beds_per_hospital=1, ambulances=2, report_window=60.0)
SEEDS = range(1, 21)


def test_both_is_the_plain_misreading() -> None:
    for seed in SEEDS:
        incident = generate_scenario(SPEC, seed=seed).incident
        assert directed_incident(incident, 0.4, seed, "both") == misread_incident(
            incident, 0.4, seed
        )
        assert triage_minus_fifo_directed(SPEC, seed, 0.4, "both") == triage_minus_fifo(
            SPEC, seed, 0.4
        )


def test_under_only_makes_casualties_less_urgent() -> None:
    changed = 0
    for seed in SEEDS:
        incident = generate_scenario(SPEC, seed=seed).incident
        seen = directed_incident(incident, 0.5, seed, "under")
        for real, got in zip(incident.casualties, seen.casualties, strict=True):
            assert got.category.urgency >= real.category.urgency
            changed += got.category is not real.category
    assert changed > 0


def test_over_only_makes_casualties_more_urgent() -> None:
    changed = 0
    for seed in SEEDS:
        incident = generate_scenario(SPEC, seed=seed).incident
        seen = directed_incident(incident, 0.5, seed, "over")
        for real, got in zip(incident.casualties, seen.casualties, strict=True):
            assert got.category.urgency <= real.category.urgency
            changed += got.category is not real.category
    assert changed > 0


@pytest.mark.parametrize("direction", ["both", "under", "over"])
def test_zero_error_rate_changes_nothing(direction: str) -> None:
    for seed in SEEDS:
        incident = generate_scenario(SPEC, seed=seed).incident
        assert directed_incident(incident, 0.0, seed, direction) == incident


def test_unknown_direction_is_refused() -> None:
    incident = generate_scenario(SPEC, seed=1).incident
    with pytest.raises(ValueError):
        directed_incident(incident, 0.1, 1, "sideways")
