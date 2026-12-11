import pytest

from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    category_served_fraction,
    paired_differences,
    paired_values,
)
from ai_intelligence_lab.fairtriage.benchmark.records import SCHEMA_VERSION, RunRecord
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import (
    MacroHorizonGiniCoverage,
    PairCoverage,
    Spread,
    macro_horizon_gini_pair_coverage,
    pair_coverage,
    spread,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import CategoryFairness, HorizonWaits

RED = category_served_fraction(TriageCategory.RED)


def record(seed, policy, has_red=True, spec_hash="h", gini=0.0):
    row = CategoryFairness(TriageCategory.RED, 1, 1, None, None, None, gini)
    rows = (row,) if has_red else ()
    return RunRecord(SCHEMA_VERSION, "s", spec_hash, seed, policy, 1, 1, 1.0, rows)


def gini_metric(record):
    if not record.categories:
        return None
    return record.categories[0].gini


def mapped_metric(values):
    def measure(record):
        if not record.categories:
            return None
        return values.get((record.seed, record.policy_name), record.categories[0].gini)

    return measure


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


def test_expected_coverage_all_records_and_zero_metrics_are_valid():
    records = [
        record(seed, policy, gini=0.0) for seed in (0, 1) for policy in ("a", "b")
    ]

    found = pair_coverage(records, "s", "a", "b", gini_metric, expected_seeds=(0, 1))

    assert found.expected_pairs == 2
    assert found.complete_record_pairs == 2
    assert found.valid_metric_pairs == 2
    assert found.valid_metric_both == 2
    assert found.invalid_metric_pairs == 0
    assert found.record_pair_coverage == 1.0
    assert found.valid_pair_coverage == 1.0
    assert found.metric_validity_given_complete_records == 1.0


def test_expected_seed_record_missing_categories_reconcile():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "b"),
        record(3, "a"),
    ]

    found = pair_coverage(
        records, "s", "a", "b", gini_metric, expected_seeds=(0, 1, 2, 3)
    )

    assert found.missing_record_first == 1
    assert found.missing_record_second == 1
    assert found.missing_record_both == 1
    assert found.complete_record_pairs == 1
    assert found.record_pair_coverage == 0.25


def test_metric_missing_categories_are_mutually_exclusive():
    records = [
        record(0, "a", has_red=False),
        record(0, "b", has_red=False),
        record(1, "a", has_red=False),
        record(1, "b"),
        record(2, "a"),
        record(2, "b", has_red=False),
        record(3, "a"),
        record(3, "b"),
    ]

    found = pair_coverage(
        records, "s", "a", "b", gini_metric, expected_seeds=(0, 1, 2, 3)
    )

    assert found.missing_metric_both == 1
    assert found.missing_metric_first == 1
    assert found.missing_metric_second == 1
    assert found.valid_metric_both == 1


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_metric_values_are_invalid(bad):
    records = [record(0, "a"), record(0, "b")]
    measure = mapped_metric({(0, "a"): bad, (0, "b"): 1.0})

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0,))

    assert found.invalid_metric_first == 1
    assert found.invalid_metric_pairs == 1
    assert found.valid_metric_pairs == 0
    assert found.valid_pair_coverage == 0.0


def test_non_finite_second_and_both_sides_are_distinguished():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "a"),
        record(1, "b"),
    ]
    measure = mapped_metric(
        {
            (0, "a"): 1.0,
            (0, "b"): float("inf"),
            (1, "a"): float("nan"),
            (1, "b"): float("-inf"),
        }
    )

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0, 1))

    assert found.invalid_metric_first == 1
    assert found.invalid_metric_second == 2
    assert found.invalid_metric_both == 1
    assert found.invalid_metric_pairs == 2


def _macro_record(policy, seed, ginis=(0.1, 0.2, 0.3, 0.4), counts=(2, 2, 2, 2)):
    waits = tuple(
        HorizonWaits(category, count, 1.0, gini)
        for category, count, gini in zip(TriageCategory, counts, ginis, strict=True)
    )
    return RunRecord(SCHEMA_VERSION, "s", "h", seed, policy, 8, 0, 1.0, (), waits)


def test_macro_horizon_gini_atomic_coverage_counts_eligible_and_excluded():
    records = [
        _macro_record("fair_wait", 0),
        _macro_record("greedy", 0),
        _macro_record("fair_wait", 1, counts=(2, 1, 2, 2)),
        _macro_record("greedy", 1),
    ]

    coverage = macro_horizon_gini_pair_coverage(
        records,
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0, 1),
    )

    assert coverage.expected_pairs == 2
    assert coverage.eligible_pairs == 1
    assert coverage.excluded_pairs == 1
    assert coverage.fewer_than_two_pairs == 1
    assert coverage.eligibility_ratio() == 0.5


def test_macro_horizon_gini_coverage_rejects_invalid_pair_identity():
    fair_wait = _macro_record("fair_wait", 0)
    greedy = RunRecord(
        SCHEMA_VERSION,
        "s",
        "different-h",
        0,
        "greedy",
        8,
        0,
        1.0,
        (),
        tuple(
            HorizonWaits(category, 2, 1.0, gini)
            for category, gini in zip(
                TriageCategory,
                (0.1, 0.2, 0.3, 0.4),
                strict=True,
            )
        ),
    )

    coverage = macro_horizon_gini_pair_coverage(
        (fair_wait, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
    )

    assert coverage.eligible_pairs == 0
    assert coverage.pair_identity_mismatch_pairs == 1


def test_duplicate_records_raise_in_pair_coverage():
    records = [record(0, "a"), record(0, "a")]

    with pytest.raises(ValueError, match="two records"):
        pair_coverage(records, "s", "a", "b", gini_metric, expected_seeds=(0,))


def test_spec_hash_mismatch_raises_in_pair_coverage():
    records = [record(0, "a", spec_hash="h1"), record(0, "b", spec_hash="h2")]

    with pytest.raises(ValueError, match="different specs"):
        pair_coverage(records, "s", "a", "b", gini_metric, expected_seeds=(0,))


def test_missing_expected_seed_manifest_has_no_denominator():
    records = [record(0, "a"), record(0, "b")]

    found = pair_coverage(records, "s", "a", "b", gini_metric)

    assert found.expected_pairs is None
    assert found.record_pair_coverage is None
    assert found.valid_pair_coverage is None
    assert found.metric_validity_given_complete_records is None
    assert found.seeds == 1


def test_empty_expected_seed_set_has_unavailable_ratios():
    found = pair_coverage([], "s", "a", "b", gini_metric, expected_seeds=())

    assert found.expected_pairs == 0
    assert found.complete_record_pairs == 0
    assert found.valid_metric_pairs == 0
    assert found.record_pair_coverage is None
    assert found.valid_pair_coverage is None
    assert found.metric_validity_given_complete_records is None


def test_duplicate_expected_seeds_raise_explicitly():
    with pytest.raises(ValueError, match="duplicate expected seed"):
        pair_coverage([], "s", "a", "b", gini_metric, expected_seeds=(0, 0))


def test_all_mutually_exclusive_categories_reconcile_to_expected_pairs():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "a"),
        record(2, "b"),
    ]

    found = pair_coverage(
        records, "s", "a", "b", gini_metric, expected_seeds=(0, 1, 2, 3)
    )

    classified = sum(
        (
            found.missing_record_first,
            found.missing_record_second,
            found.missing_record_both,
            found.missing_metric_both,
            found.missing_metric_first,
            found.missing_metric_second,
            found.invalid_metric_first,
            found.invalid_metric_second,
            found.invalid_metric_both,
            found.valid_metric_both,
        )
    )

    assert classified == found.expected_pairs


def test_paired_values_and_differences_remain_strict_and_zero_preserving():
    records = [record(0, "a", gini=0.0), record(0, "b", gini=0.0)]

    assert paired_values(records, "s", "a", "b", gini_metric) == [(0.0, 0.0)]
    assert paired_differences(records, "s", "a", "b", gini_metric) == [0.0]


def test_explicit_manifest_used_counts_both_present_values_regardless_of_finiteness():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "a"),
        record(1, "b"),
        record(2, "a", has_red=False),
        record(2, "b"),
        record(3, "a", has_red=False),
        record(3, "b", has_red=False),
    ]
    measure = mapped_metric(
        {
            (0, "a"): 1.0,
            (0, "b"): 0.5,
            (1, "a"): float("nan"),
            (1, "b"): 0.5,
            (2, "b"): float("inf"),
        }
    )

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0, 1, 2, 3))

    assert found.used == 2
    assert found.seeds == 4
    assert found.missing_metric_first == 1
    assert found.missing_metric_both == 1


def test_missing_first_with_invalid_second_has_overlapping_diagnostics():
    records = [record(0, "a", has_red=False), record(0, "b")]
    measure = mapped_metric({(0, "b"): float("inf")})

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0,))

    assert found.missing_metric_first == 1
    assert found.invalid_metric_second == 1
    assert found.invalid_metric_pairs == 1
    assert found.used == 0


def test_missing_second_with_invalid_first_has_overlapping_diagnostics():
    records = [record(0, "a"), record(0, "b", has_red=False)]
    measure = mapped_metric({(0, "a"): float("inf")})

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0,))

    assert found.missing_metric_second == 1
    assert found.invalid_metric_first == 1
    assert found.invalid_metric_pairs == 1
    assert found.used == 0


def test_one_invalid_side_and_one_finite_side_are_distinguished():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "a"),
        record(1, "b"),
    ]
    measure = mapped_metric(
        {
            (0, "a"): float("nan"),
            (0, "b"): 1.0,
            (1, "a"): -2.0,
            (1, "b"): float("-inf"),
        }
    )

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0, 1))

    assert found.invalid_metric_first == 1
    assert found.invalid_metric_second == 1
    assert found.invalid_metric_both == 0
    assert found.invalid_metric_pairs == 2
    assert found.used == 2


def test_both_invalid_values_are_distinguished_and_counted_once():
    records = [record(0, "a"), record(0, "b")]
    measure = mapped_metric({(0, "a"): float("inf"), (0, "b"): float("-inf")})

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0,))

    assert found.invalid_metric_first == 1
    assert found.invalid_metric_second == 1
    assert found.invalid_metric_both == 1
    assert found.invalid_metric_pairs == 1
    assert found.invalid_complete_metric_pairs == 1
    assert found.valid_metric_pairs == 0
    assert found.used == 1


def test_none_none_does_not_increment_invalid_diagnostics():
    records = [
        record(0, "a", has_red=False),
        record(0, "b", has_red=False),
    ]

    found = pair_coverage(records, "s", "a", "b", gini_metric, expected_seeds=(0,))

    assert found.missing_metric_both == 1
    assert found.invalid_metric_first == 0
    assert found.invalid_metric_second == 0
    assert found.invalid_metric_both == 0
    assert found.invalid_metric_pairs == 0
    assert found.used == 0


def test_negative_finite_metric_values_are_valid():
    records = [record(0, "a"), record(0, "b")]
    measure = mapped_metric({(0, "a"): -1.0, (0, "b"): -2.0})

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0,))

    assert found.valid_metric_pairs == 1
    assert found.valid_metric_both == 1
    assert found.used == 1
    assert found.invalid_metric_pairs == 0


@pytest.mark.parametrize("bad_seed", [-1, True, False, 1.5, "1"])
def test_invalid_expected_seed_values_raise(bad_seed):
    with pytest.raises(ValueError, match="expected seeds"):
        pair_coverage([], "s", "a", "b", gini_metric, expected_seeds=(bad_seed,))


def test_observed_seed_outside_explicit_manifest_raises():
    records = [record(0, "a"), record(0, "b")]

    with pytest.raises(ValueError, match="outside the expected seed manifest"):
        pair_coverage(records, "s", "a", "b", gini_metric, expected_seeds=(1,))


def test_generator_expected_seed_manifest_is_consumed_once():
    records = [record(0, "a"), record(0, "b")]

    found = pair_coverage(
        records,
        "s",
        "a",
        "b",
        gini_metric,
        expected_seeds=(seed for seed in (0,)),
    )

    assert found.expected_pairs == 1
    assert found.complete_record_pairs == 1


def test_empty_records_with_non_empty_manifest_are_all_missing_both_records():
    found = pair_coverage([], "s", "a", "b", gini_metric, expected_seeds=(0, 1))

    assert found.expected_pairs == 2
    assert found.missing_record_both == 2
    assert found.complete_record_pairs == 0
    assert found.used == 0
    assert found.record_pair_coverage == 0.0
    assert found.valid_pair_coverage == 0.0
    assert found.metric_validity_given_complete_records is None


def test_legacy_fields_without_manifest_include_invalid_values_in_used():
    records = [record(0, "a"), record(0, "b")]
    measure = mapped_metric({(0, "a"): float("nan"), (0, "b"): 1.0})

    found = pair_coverage(records, "s", "a", "b", measure)

    assert found.seeds == 1
    assert found.used == 1
    assert found.missing_first_only == 0
    assert found.missing_second_only == 0
    assert found.missing_both == 0


def test_invalid_counter_inclusion_exclusion_reconciles():
    records = [
        record(0, "a", has_red=False),
        record(0, "b"),
        record(1, "a"),
        record(1, "b", has_red=False),
        record(2, "a"),
        record(2, "b"),
        record(3, "a"),
        record(3, "b"),
    ]
    measure = mapped_metric(
        {
            (0, "b"): float("inf"),
            (1, "a"): float("inf"),
            (2, "a"): float("inf"),
            (2, "b"): float("-inf"),
            (3, "a"): 1.0,
            (3, "b"): 0.5,
        }
    )

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0, 1, 2, 3))

    assert found.invalid_metric_pairs == (
        found.invalid_metric_first
        + found.invalid_metric_second
        - found.invalid_metric_both
    )


def test_primary_mutually_exclusive_categories_reconcile_with_invalid_complete_pairs():
    records = [
        record(0, "a"),
        record(0, "b"),
        record(1, "a"),
        record(1, "b", has_red=False),
        record(2, "a", has_red=False),
        record(2, "b", has_red=False),
        record(3, "a"),
        record(3, "b"),
    ]
    measure = mapped_metric(
        {
            (0, "a"): float("nan"),
            (0, "b"): 1.0,
            (1, "a"): 1.0,
        }
    )

    found = pair_coverage(records, "s", "a", "b", measure, expected_seeds=(0, 1, 2, 3))

    classified = (
        found.missing_record_first
        + found.missing_record_second
        + found.missing_record_both
        + found.missing_metric_both
        + found.missing_metric_first
        + found.missing_metric_second
        + found.valid_metric_pairs
        + found.invalid_complete_metric_pairs
    )

    assert classified == found.expected_pairs


def test_spread_handles_extreme_finite_magnitudes_without_overflow():
    extreme = spread([1e308, -1e308])
    same_extreme = spread([1e308, 1e308])

    assert extreme.median == 0.0
    assert extreme.q05 == pytest.approx(-9e307)
    assert extreme.q95 == pytest.approx(9e307)
    assert same_extreme == Spread(2, 1e308, 1e308, 1e308, 1e308, 1e308)


def test_pair_coverage_rejects_boolean_metric_values():
    records = [record(0, "a"), record(0, "b")]

    with pytest.raises(ValueError, match="numeric or None"):
        pair_coverage(records, "s", "a", "b", lambda _r: True, expected_seeds=(0,))
