import pytest

from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    category_served_fraction,
    paired_differences,
)
from ai_intelligence_lab.fairtriage.benchmark.records import SCHEMA_VERSION, RunRecord
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import (
    PairCoverage,
    Spread,
    pair_coverage,
    spread,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import CategoryFairness

RED = category_served_fraction(TriageCategory.RED)


def record(seed, policy, has_red=True):
    row = CategoryFairness(TriageCategory.RED, 1, 1, None, None, None, 0.0)
    rows = (row,) if has_red else ()
    return RunRecord(SCHEMA_VERSION, "s", "h", seed, policy, 1, 1, 1.0, rows)


def test_spread_of_the_integers_from_0_to_20():
    values = [float(value) for value in range(20, -1, -1)]

    assert spread(values) == Spread(21, 10.0, 1.0, 19.0, 0.0, 20.0)


def test_one_large_value_does_not_move_the_median():
    values = [0.0] * 9 + [1000.0]

    found = spread(values)

    assert (found.median, found.q05, found.maximum) == (0.0, 0.0, 1000.0)
    assert found.q95 == pytest.approx(550.0)


def test_a_single_value_is_its_own_spread():
    assert spread([3.0]) == Spread(1, 3.0, 3.0, 3.0, 3.0, 3.0)


@pytest.mark.parametrize("values", [[], [1.0, float("nan")], [float("inf")]])
def test_spread_refuses_empty_or_unfinite_values(values):
    with pytest.raises(ValueError):
        spread(values)


def test_coverage_says_which_side_was_missing():
    sides = [(True, True), (False, True), (True, False), (True, False), (False, False)]
    records = [
        record(seed, policy, has_red)
        for seed, pair in enumerate(sides)
        for policy, has_red in zip(("a", "b"), pair, strict=True)
    ]

    found = pair_coverage(records, "s", "a", "b", RED)

    assert found == PairCoverage(5, 1, 1, 2, 1)
    assert found.used == len(paired_differences(records, "s", "a", "b", RED))


def test_coverage_refuses_a_seed_missing_under_one_policy():
    with pytest.raises(ValueError, match="both policies"):
        pair_coverage([record(0, "a")], "s", "a", "b", RED)
