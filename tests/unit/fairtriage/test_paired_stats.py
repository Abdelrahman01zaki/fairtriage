import pytest

from ai_intelligence_lab.fairtriage.benchmark.stats import PairedSummary, paired_summary


def test_no_differences_give_a_zero_interval():
    summary = paired_summary([0.0] * 100)

    assert (summary.mean, summary.low, summary.high) == (0.0, 0.0, 0.0)
    assert summary.share_positive == summary.share_negative == 0.0


def test_a_constant_difference_has_no_spread():
    summary = paired_summary([2.0] * 100)

    assert (summary.low, summary.high) == (2.0, 2.0)


def test_the_same_seed_gives_the_same_interval():
    data = [float(i % 7 - 3) for i in range(100)]

    assert paired_summary(data, seed=3) == paired_summary(data, seed=3)


def test_the_interval_contains_the_mean_and_the_signs_are_counted():
    data = [1.0] * 40 + [-1.0] * 20 + [0.0] * 60

    summary = paired_summary(data)

    assert summary.n == 120
    assert summary.low <= summary.mean <= summary.high
    assert summary.mean == pytest.approx(1 / 6)
    assert summary.share_positive == pytest.approx(1 / 3)
    assert summary.share_negative == pytest.approx(1 / 6)


def test_a_clear_effect_excludes_zero():
    summary = paired_summary([1.0] * 95 + [0.0] * 5)

    assert summary.low > 0


def test_too_few_pairs_are_refused():
    with pytest.raises(ValueError, match="at least"):
        paired_summary([1.0] * 5)


@pytest.mark.parametrize(
    "settings", [{"confidence": 1.0}, {"confidence": 0.0}, {"resamples": 10}]
)
def test_bad_settings_are_refused(settings):
    with pytest.raises(ValueError):
        paired_summary([1.0] * 100, **settings)


def test_a_non_finite_difference_is_refused():
    with pytest.raises(ValueError, match="finite"):
        paired_summary([1.0] * 99 + [float("nan")])


def test_extreme_finite_differences_preserve_determinism_without_overflow():
    data = [1e308] * 100

    first = paired_summary(data, seed=5)
    second = paired_summary(data, seed=5)

    assert first == second
    assert first.mean == pytest.approx(1e308)
    assert first.low == pytest.approx(1e308)
    assert first.high == pytest.approx(1e308)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"resamples": True},
        {"resamples": 100.0},
        {"seed": True},
        {"seed": 1.5},
        {"min_pairs": True},
        {"min_pairs": 100.0},
        {"confidence": True},
        {"confidence": float("nan")},
    ],
)
def test_paired_summary_rejects_booleans_and_floats_for_int_settings(kwargs):
    with pytest.raises(ValueError):
        paired_summary([1.0] * 100, **kwargs)


def test_paired_summary_rejects_boolean_differences():
    with pytest.raises(ValueError):
        paired_summary([True] * 100)


def test_paired_summary_rejects_an_unrepresentably_large_difference():
    with pytest.raises(ValueError):
        paired_summary([10**1000] + [0] * 99)


@pytest.mark.parametrize(
    "field",
    ["mean", "low", "high", "share_positive", "share_negative"],
)
def test_paired_summary_rejects_unrepresentably_large_numeric_fields(field):
    fields = {
        "n": 1,
        "mean": 0.0,
        "low": 0.0,
        "high": 0.0,
        "share_positive": 0.0,
        "share_negative": 0.0,
    }
    fields[field] = 10**1000

    with pytest.raises(ValueError):
        PairedSummary(**fields)
