import random

import pytest

from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.triage.start import classify
from ai_intelligence_lab.fairtriage.triage.synthetic import (
    assessment_for,
    observe,
)


@pytest.mark.parametrize("category", list(TriageCategory))
def test_generated_observations_are_classified_as_their_category(
    category: TriageCategory,
) -> None:
    rng = random.Random(1)
    for _ in range(300):
        assert classify(assessment_for(category, rng)).category is category


def test_zero_error_rate_keeps_the_observations() -> None:
    rng = random.Random(2)
    for category in TriageCategory:
        truth = assessment_for(category, rng)
        assert observe(truth, rng, 0.0) == truth


def test_full_error_rate_still_builds_valid_observations() -> None:
    rng = random.Random(3)
    for category in TriageCategory:
        for _ in range(200):
            seen = observe(assessment_for(category, rng), rng, 1.0)
            assert classify(seen).category in TriageCategory


def test_errors_can_change_the_category() -> None:
    rng = random.Random(4)
    seen = {
        classify(observe(assessment_for(TriageCategory.RED, rng), rng, 0.5)).category
        for _ in range(400)
    }
    assert len(seen) > 1


def test_same_seed_gives_the_same_observations() -> None:
    def run() -> list[object]:
        rng = random.Random(5)
        return [
            observe(assessment_for(TriageCategory.RED, rng), rng, 0.3)
            for _ in range(50)
        ]

    assert run() == run()


@pytest.mark.parametrize("rate", [-0.1, 1.1])
def test_error_rate_outside_zero_to_one_is_refused(rate: float) -> None:
    rng = random.Random(6)
    truth = assessment_for(TriageCategory.GREEN, rng)
    with pytest.raises(ValueError):
        observe(truth, rng, rate)
