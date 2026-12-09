"""Synthetic observations for a casualty of a known category.

``assessment_for`` builds observations that START classifies as the given
category. ``observe`` then adds reading errors, so an experiment can ask how
a wrong category changes a policy comparison. The errors are invented, they
are not measured in the field.
"""

import random

from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.triage.assessment import Assessment

_MAX_RATE = 45.0


def assessment_for(category: TriageCategory, rng: random.Random) -> Assessment:
    """Observations that START turns into ``category``."""
    if category is TriageCategory.GREEN:
        return Assessment(
            True, rng.uniform(12.0, 24.0), True, rng.uniform(0.5, 2.0), True
        )
    if category is TriageCategory.BLACK:
        return Assessment(False, 0.0, False, 3.0, False)
    if category is TriageCategory.YELLOW:
        return Assessment(
            False, rng.uniform(10.0, 29.0), True, rng.uniform(0.5, 2.0), True
        )
    reason = rng.randrange(4)
    if reason == 0:
        return Assessment(
            False, 0.0, False, 3.0, False, breathes_after_airway_opened=True
        )
    if reason == 1:
        return Assessment(False, rng.uniform(31.0, _MAX_RATE), True, 1.5, True)
    if reason == 2:
        if rng.random() < 0.5:
            return Assessment(False, rng.uniform(12.0, 28.0), False, 1.5, True)
        return Assessment(
            False, rng.uniform(12.0, 28.0), True, rng.uniform(2.1, 4.0), True
        )
    return Assessment(False, rng.uniform(12.0, 28.0), True, 1.5, False)


def observe(truth: Assessment, rng: random.Random, error_rate: float) -> Assessment:
    """``truth`` as a rescuer might misread it, at ``error_rate`` per reading."""
    if not 0.0 <= error_rate <= 1.0:
        raise ValueError("error_rate must be between 0 and 1")

    def flip(value: bool) -> bool:
        return (not value) if rng.random() < error_rate else value

    can_walk = flip(truth.can_walk)
    pulse = flip(truth.radial_pulse_present)
    obeys = flip(truth.obeys_commands)
    if rng.random() < error_rate:
        breaths = rng.uniform(0.0, _MAX_RATE)
    else:
        breaths = truth.breaths_per_minute
    if rng.random() < error_rate:
        refill = rng.uniform(0.5, 4.0)
    else:
        refill = truth.capillary_refill_seconds
    airway = truth.breathes_after_airway_opened and breaths == 0.0
    return Assessment(can_walk, breaths, pulse, refill, obeys, airway)
