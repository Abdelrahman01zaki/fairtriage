import dataclasses
import math

import pytest

from ai_intelligence_lab.allocation.optimal import optimal_allocate
from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec

CELL = grid_specialty.grid_specs()["b3_a2_w240"]
OPTIMAL = Policy("optimal", optimal_allocate)


def test_a_spec_keeps_beds_taken_by_default():
    assert ScenarioSpec().stay_minutes is None


@pytest.mark.parametrize("bad", [0, -1.0, math.nan, math.inf])
def test_a_stay_must_be_positive_and_finite(bad):
    with pytest.raises(ValueError, match="stay_minutes"):
        ScenarioSpec(stay_minutes=bad)


def test_a_stay_changes_the_spec_hash_and_none_does_not():
    base = ScenarioSpec()

    assert spec_hash(dataclasses.replace(base, stay_minutes=None)) == spec_hash(base)
    assert spec_hash(dataclasses.replace(base, stay_minutes=30.0)) != spec_hash(base)


def test_run_once_applies_the_stay_of_its_spec():
    held = run_once("cell", CELL, seed=131, policy=OPTIMAL)
    freed_spec = dataclasses.replace(CELL, stay_minutes=30.0)
    freed = run_once("cell", freed_spec, seed=131, policy=OPTIMAL)

    assert held.unserved_total == 3
    assert freed.unserved_total == 0
    assert freed.spec_hash != held.spec_hash
