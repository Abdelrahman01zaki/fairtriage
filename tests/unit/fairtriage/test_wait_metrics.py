from types import SimpleNamespace

import pytest

from ai_intelligence_lab.fairtriage.benchmark import (
    grid,
    grid_repositioning,
    grid_specialty,
)
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    DEFAULT_METRIC,
    GRID_METRIC_NAMES,
    METRIC_NAMES,
    atomic_macro_eligibility,
    classify_macro_pairs,
    macro_horizon_gini,
    macro_horizon_gini_pair_difference,
    macro_paired_differences,
    metric_by_name,
    paired_differences,
    total_horizon_wait,
)
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    RunRecord,
    spec_hash,
)
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records
from ai_intelligence_lab.fairtriage.benchmark.uncertainty import (
    macro_horizon_gini_pair_coverage,
    summarize_macro_horizon_gini,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    CategoryFairness,
    HorizonWaits,
)

GRIDS = [grid, grid_specialty]
GRID_MODULES = [grid, grid_specialty, grid_repositioning]


def _macro_record(policy="greedy", ginis=(0.1, 0.2, 0.3, 0.4), seed=1, spec_hash="h"):
    waits = tuple(
        HorizonWaits(category, 2, 1.0, gini)
        for category, gini in zip(TriageCategory, ginis, strict=True)
    )
    return RunRecord(
        SCHEMA_VERSION,
        "s",
        spec_hash,
        seed,
        policy,
        8,
        0,
        1.0,
        (),
        waits,
    )


def _gini_record():
    categories = tuple(
        CategoryFairness(category, 2, 0, 1.0, 1.0, 1.0, (index + 1) / 10)
        for index, category in enumerate(TriageCategory)
    )
    horizon_waits = tuple(
        HorizonWaits(category, 2, 1.0, (index + 1) / 100)
        for index, category in enumerate(TriageCategory)
    )
    return RunRecord(
        SCHEMA_VERSION,
        "s",
        "h",
        0,
        "p",
        8,
        0,
        1.0,
        categories,
        horizon_waits,
    )


def _record(*pairs):
    items = tuple(SimpleNamespace(count=c, mean_wait=w) for c, w in pairs)
    return SimpleNamespace(horizon_waits=items)


def test_total_horizon_wait_is_count_times_mean_summed():
    # 2 * 5.0 + 3 * 1.0, worked out by hand.
    assert total_horizon_wait(_record((2, 5.0), (3, 1.0))) == 13.0


def test_total_horizon_wait_is_none_without_horizon_waits():
    assert total_horizon_wait(_record()) is None


def test_total_horizon_wait_raises_on_product_or_sum_overflow():
    with pytest.raises(OverflowError):
        total_horizon_wait(_record((2, 1e308)))
    with pytest.raises(OverflowError):
        total_horizon_wait(_record((1, 1e308), (1, 1e308)))


def test_macro_horizon_gini_is_equal_weight_across_four_categories():
    record = _macro_record(ginis=(0.0, 0.2, 0.4, 0.8))
    assert macro_horizon_gini(record) == pytest.approx(0.35)


def test_macro_horizon_gini_paired_difference_sign():
    fair_wait = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4))
    greedy = _macro_record("greedy", ginis=(0.2, 0.3, 0.4, 0.5))
    assert macro_horizon_gini_pair_difference(fair_wait, greedy) == pytest.approx(-0.1)


def test_macro_horizon_gini_requires_all_four_categories():
    waits = (
        HorizonWaits(TriageCategory.RED, 2, 1.0, 0.1),
        HorizonWaits(TriageCategory.YELLOW, 2, 1.0, 0.2),
        HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.3),
    )
    record = RunRecord(SCHEMA_VERSION, "s", "h", 1, "greedy", 6, 0, 1.0, (), waits)
    assert macro_horizon_gini(record) is None


@pytest.mark.parametrize("count", [0, 1])
def test_macro_horizon_gini_requires_two_per_category(count):
    waits = tuple(
        HorizonWaits(category, count if index == 0 else 2, 1.0, 0.0)
        for index, category in enumerate(TriageCategory)
    )
    record = RunRecord(SCHEMA_VERSION, "s", "h", 1, "greedy", 8, 0, 1.0, (), waits)
    assert macro_horizon_gini(record) is None


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_macro_horizon_gini_rejects_non_finite_category_values(bad):
    waits = tuple(
        HorizonWaits(category, 2, 1.0, gini)
        for category, gini in zip(
            TriageCategory,
            (0.1, 0.2, 0.4, 0.4),
            strict=True,
        )
    )
    invalid = list(waits)
    invalid[2] = HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.4)
    object.__setattr__(invalid[2], "gini", bad)
    record = RunRecord(
        SCHEMA_VERSION, "s", "h", 1, "greedy", 8, 0, 1.0, (), tuple(invalid)
    )
    assert macro_horizon_gini(record) is None


def test_zero_gini_is_valid_not_missing():
    record = _macro_record(ginis=(0.0, 0.0, 0.0, 0.0))
    assert macro_horizon_gini(record) == 0.0


def test_atomic_macro_eligibility_rejects_one_invalid_of_eight_values():
    fair_wait = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=7)
    green = HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.4)
    object.__setattr__(green, "gini", float("inf"))
    greedy_waits = (
        HorizonWaits(TriageCategory.RED, 2, 1.0, 0.2),
        HorizonWaits(TriageCategory.YELLOW, 2, 1.0, 0.3),
        green,
        HorizonWaits(TriageCategory.BLACK, 2, 1.0, 0.5),
    )
    greedy = RunRecord(
        SCHEMA_VERSION, "s", "h", 7, "greedy", 8, 0, 1.0, (), greedy_waits
    )
    eligibility = atomic_macro_eligibility(fair_wait, greedy)
    assert not eligibility.eligible
    assert any("invalid_metric" in reason for _, reason in eligibility.categories)


def test_macro_paired_differences_excludes_ineligible_pairs_atomically():
    fair_wait = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=7)
    greedy_waits = (
        HorizonWaits(TriageCategory.RED, 2, 1.0, 0.2),
        HorizonWaits(TriageCategory.YELLOW, 1, 1.0, None),
        HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.4),
        HorizonWaits(TriageCategory.BLACK, 2, 1.0, 0.5),
    )
    greedy = RunRecord(
        SCHEMA_VERSION, "s", "h", 7, "greedy", 8, 0, 1.0, (), greedy_waits
    )
    differences, exclusions = macro_paired_differences(
        (fair_wait, greedy), "s", "fair_wait", "greedy"
    )
    assert differences == []
    assert exclusions
    assert exclusions[0].reason == "atomic_eligibility_failed"


def test_paired_differences_raises_on_difference_overflow():
    records = [
        RunRecord(
            SCHEMA_VERSION,
            "s",
            "h",
            0,
            "a",
            1,
            0,
            1.0,
            (CategoryFairness(TriageCategory.RED, 1, 0, 1.0, 1.0, 1.0, None),),
        ),
        RunRecord(
            SCHEMA_VERSION,
            "s",
            "h",
            0,
            "b",
            1,
            0,
            1.0,
            (CategoryFairness(TriageCategory.RED, 1, 0, 1.0, 1.0, 1.0, None),),
        ),
    ]
    with pytest.raises(OverflowError):
        paired_differences(
            records,
            "s",
            "a",
            "b",
            lambda r: 1e308 if r.policy_name == "a" else -1e308,
        )


def test_grid_metric_registry_preserves_core_names_and_default():
    gini_names = tuple(f"{category.name.lower()}_gini" for category in TriageCategory)
    horizon_gini_names = tuple(
        f"{category.name.lower()}_horizon_gini" for category in TriageCategory
    )

    assert METRIC_NAMES == (
        "red_served",
        "red_wait",
        "black_wait",
        "total_wait",
        "macro_horizon_gini",
    )
    assert METRIC_NAMES + gini_names + horizon_gini_names == GRID_METRIC_NAMES
    assert DEFAULT_METRIC == "red_served"


def test_all_eight_gini_metric_selectors_resolve_to_their_category():
    record = _gini_record()

    for index, category in enumerate(TriageCategory):
        category_name = category.name.lower()
        assert metric_by_name(f"{category_name}_gini")(record) == (index + 1) / 10
        assert (
            metric_by_name(f"{category_name}_horizon_gini")(record) == (index + 1) / 100
        )


def test_every_grid_metric_name_resolves_and_an_unknown_one_is_rejected():
    for name in GRID_METRIC_NAMES:
        assert callable(metric_by_name(name))
    with pytest.raises(ValueError, match="unknown metric"):
        metric_by_name("nope")


@pytest.mark.parametrize("module", GRID_MODULES)
@pytest.mark.parametrize("name", GRID_METRIC_NAMES)
def test_each_grid_cli_accepts_every_registered_metric(module, name, monkeypatch):
    selected = []
    monkeypatch.setattr(module, "read_records", lambda path: ())
    monkeypatch.setattr(
        module,
        "summarize",
        lambda records, *, min_pairs=100, metric=DEFAULT_METRIC, expected_seeds=None: (
            selected.append((metric, expected_seeds)) or ()
        ),
    )
    monkeypatch.setattr(module, "format_table", lambda rows: "table")

    assert module.main(["summarize", "saved.jsonl", "--metric", name]) == 0
    assert selected == [(name, None)]


@pytest.mark.parametrize("module", GRID_MODULES)
def test_grid_cli_default_summary_metric_and_output_are_unchanged(
    module, monkeypatch, capsys
):
    selected = []
    monkeypatch.setattr(module, "read_records", lambda path: ())
    monkeypatch.setattr(
        module,
        "summarize",
        lambda records, *, min_pairs=100, metric=DEFAULT_METRIC, expected_seeds=None: (
            selected.append((metric, expected_seeds)) or ()
        ),
    )
    monkeypatch.setattr(module, "format_table", lambda rows: "legacy table")

    assert module.main(["summarize", "saved.jsonl"]) == 0
    assert selected == [(DEFAULT_METRIC, None)]
    assert capsys.readouterr().out == "legacy table\n"


@pytest.mark.parametrize("module", GRID_MODULES)
def test_grid_cli_passes_explicit_seed_manifest(module, monkeypatch):
    selected = []
    monkeypatch.setattr(module, "read_records", lambda path: ())
    monkeypatch.setattr(
        module,
        "summarize",
        lambda records, *, min_pairs=100, metric=DEFAULT_METRIC, expected_seeds=None: (
            selected.append(expected_seeds) or ()
        ),
    )
    monkeypatch.setattr(module, "format_table", lambda rows: "table")

    assert module.main(["summarize", "saved.jsonl", "--seeds", "3"]) == 0
    assert tuple(selected[0]) == (0, 1, 2)


@pytest.mark.parametrize("module", GRIDS)
def test_a_stay_changes_every_hash_and_no_name(module):
    plain = module.grid_specs()
    stayed = module.grid_specs(stay_minutes=60.0)

    assert list(stayed) == list(plain)
    assert all(spec_hash(stayed[n]) != spec_hash(plain[n]) for n in plain)


def test_total_wait_is_conserved_without_specialty_and_stay():
    records = grid.run_grid(range(3))
    metric = metric_by_name("total_wait")

    for name in grid.grid_specs():
        diffs = paired_differences(records, name, grid.TRIAGE, grid.FIRST_COME, metric)
        assert max(abs(d) for d in diffs) < 1e-9


def test_macro_horizon_gini_end_to_end_valid_and_deterministic():
    fair_0 = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=0)
    greedy_0 = _macro_record("greedy", ginis=(0.2, 0.3, 0.4, 0.5), seed=0)
    fair_1 = _macro_record("fair_wait", ginis=(0.0, 0.2, 0.2, 0.0), seed=1)
    greedy_1 = _macro_record("greedy", ginis=(0.1, 0.2, 0.3, 0.1), seed=1)
    records = (fair_0, greedy_0, fair_1, greedy_1)

    first = summarize_macro_horizon_gini(
        records,
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0, 1),
        min_pairs=1,
    )
    second = summarize_macro_horizon_gini(
        reversed(records),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0, 1),
        min_pairs=1,
    )

    assert first.differences == pytest.approx((-0.1, -0.075))
    assert first.summary is not None
    assert first.summary.n == 2
    assert first.summary.mean == pytest.approx(-0.0875)
    assert first.coverage.eligible_pairs == 2
    assert first.coverage.excluded_pairs == 0
    assert second.differences == first.differences
    assert second.summary == first.summary
    assert second.coverage == first.coverage


def test_macro_horizon_gini_end_to_end_invalid_is_atomic():
    fair = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=7)
    invalid_green = HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.4)
    object.__setattr__(invalid_green, "gini", float("inf"))
    greedy = RunRecord(
        SCHEMA_VERSION,
        "s",
        "h",
        7,
        "greedy",
        8,
        0,
        1.0,
        (),
        (
            HorizonWaits(TriageCategory.RED, 2, 1.0, 0.2),
            HorizonWaits(TriageCategory.YELLOW, 2, 1.0, 0.3),
            invalid_green,
            HorizonWaits(TriageCategory.BLACK, 2, 1.0, 0.5),
        ),
    )

    result = summarize_macro_horizon_gini(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(7,),
        min_pairs=1,
    )

    assert result.differences == ()
    assert result.summary is None
    assert result.coverage.expected_pairs == 1
    assert result.coverage.eligible_pairs == 0
    assert result.coverage.excluded_pairs == 1
    assert result.coverage.invalid_metric_pairs == 1
    assert result.exclusions[0].reason == "atomic_eligibility_failed"


def test_macro_horizon_gini_edge_values_zero_negative_and_above_one():
    zero = _macro_record("fair_wait", ginis=(0.0, 0.0, 0.0, 0.0), seed=0)
    greedy_zero = _macro_record("greedy", ginis=(0.0, 0.0, 0.0, 0.0), seed=0)
    negative = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=1)
    object.__setattr__(negative.horizon_waits[0], "gini", -0.1)
    greedy_negative = _macro_record("greedy", ginis=(0.1, 0.2, 0.3, 0.4), seed=1)
    above = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=2)
    object.__setattr__(above.horizon_waits[0], "gini", 1.1)
    greedy_above = _macro_record("greedy", ginis=(0.1, 0.2, 0.3, 0.4), seed=2)

    zero_result = summarize_macro_horizon_gini(
        (zero, greedy_zero),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    negative_result = summarize_macro_horizon_gini(
        (negative, greedy_negative),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(1,),
        min_pairs=1,
    )
    above_result = summarize_macro_horizon_gini(
        (above, greedy_above),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(2,),
        min_pairs=1,
    )

    assert zero_result.differences == (0.0,)
    assert negative_result.coverage.invalid_metric_pairs == 1
    assert above_result.coverage.invalid_metric_pairs == 1


def test_macro_horizon_gini_identity_duplicate_missing_and_manifest_errors():
    fair = _macro_record("fair_wait", seed=0)
    greedy = _macro_record("greedy", seed=0)

    coverage = macro_horizon_gini_pair_coverage(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
    )
    assert coverage.eligible_pairs == 1

    with pytest.raises(ValueError, match="two records"):
        summarize_macro_horizon_gini(
            (fair, fair),
            "s",
            "fair_wait",
            "greedy",
            expected_seeds=(0,),
        )

    with pytest.raises(ValueError, match="two records"):
        macro_horizon_gini_pair_coverage(
            (fair, fair),
            "s",
            "fair_wait",
            "greedy",
            expected_seeds=(0,),
        )

    wrong_name = RunRecord(
        SCHEMA_VERSION,
        "different-s",
        "h",
        1,
        "fair_wait",
        8,
        0,
        1.0,
        (),
        fair.horizon_waits,
    )
    wrong_hash = RunRecord(
        SCHEMA_VERSION,
        "s",
        "different-h",
        0,
        "greedy",
        8,
        0,
        1.0,
        (),
        greedy.horizon_waits,
    )

    missing_result = summarize_macro_horizon_gini(
        (fair,),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0, 1),
        min_pairs=1,
    )
    assert missing_result.coverage.missing_record_pairs == 2

    name_result = summarize_macro_horizon_gini(
        (
            wrong_name,
            RunRecord(
                SCHEMA_VERSION,
                "s",
                "h",
                1,
                "greedy",
                8,
                0,
                1.0,
                (),
                greedy.horizon_waits,
            ),
        ),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(1,),
        min_pairs=1,
    )
    assert name_result.coverage.pair_identity_mismatch_pairs == 1

    hash_result = summarize_macro_horizon_gini(
        (fair, wrong_hash),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    assert hash_result.coverage.pair_identity_mismatch_pairs == 1

    with pytest.raises(ValueError, match="outside the expected seed manifest"):
        summarize_macro_horizon_gini(
            (fair, greedy),
            "s",
            "fair_wait",
            "greedy",
            expected_seeds=(1,),
            min_pairs=1,
        )


def test_macro_horizon_gini_multiple_reasons_and_expected_total():
    fair = RunRecord(
        SCHEMA_VERSION,
        "s",
        "h",
        0,
        "fair_wait",
        8,
        0,
        1.0,
        (),
        (
            HorizonWaits(TriageCategory.RED, 1, 1.0, None),
            HorizonWaits(TriageCategory.YELLOW, 1, 1.0, None),
            HorizonWaits(TriageCategory.GREEN, 1, 1.0, None),
            HorizonWaits(TriageCategory.BLACK, 1, 1.0, None),
        ),
    )
    greedy = _macro_record("greedy", seed=0)
    result = summarize_macro_horizon_gini(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    assert result.coverage.expected_pairs == 1
    assert result.coverage.eligible_pairs + result.coverage.excluded_pairs == 1
    assert result.coverage.fewer_than_two_pairs == 1
    assert result.coverage.missing_metric_pairs == 1


@pytest.mark.parametrize("bad", [True, 1.0, 0, -1])
def test_macro_summary_rejects_invalid_min_pairs_even_with_no_eligible_pairs(bad):
    with pytest.raises(ValueError, match="min_pairs"):
        summarize_macro_horizon_gini(
            (),
            "s",
            "fair_wait",
            "greedy",
            expected_seeds=(0,),
            min_pairs=bad,
        )


def test_macro_coverage_empty_manifest_is_unambiguously_reconciled():
    coverage = macro_horizon_gini_pair_coverage(
        (),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(),
    )
    assert coverage.expected_pairs == 0
    assert coverage.eligible_pairs == 0
    assert coverage.excluded_pairs == 0
    assert coverage.reasons == ()
    assert coverage.eligibility_ratio() is None


def test_macro_summary_rejects_equal_policy_names():
    with pytest.raises(ValueError, match="compare two different policies"):
        classify_macro_pairs((), "s", "same", "same")


def test_atomic_macro_eligibility_rejects_seed_mismatch_directly():
    fair = _macro_record("fair_wait", seed=0)
    greedy = _macro_record("greedy", seed=1)
    eligibility = atomic_macro_eligibility(fair, greedy)
    assert not eligibility.eligible
    assert eligibility.reason == "pair_seed_mismatch"


def test_atomic_macro_category_defects_exclude_entire_pair():
    red = HorizonWaits(TriageCategory.RED, 1, 1.0, None)
    yellow = HorizonWaits(TriageCategory.YELLOW, 2, 1.0, 0.2)
    green = HorizonWaits(TriageCategory.GREEN, 2, 1.0, 0.3)
    object.__setattr__(yellow, "gini", float("nan"))
    object.__setattr__(green, "gini", -0.1)
    fair_waits = (red, yellow, green)
    fair = RunRecord(
        SCHEMA_VERSION, "s", "h", 0, "fair_wait", 8, 0, 1.0, (), fair_waits
    )
    greedy = _macro_record("greedy", seed=0)

    result = summarize_macro_horizon_gini(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )

    assert result.differences == ()
    assert result.coverage.expected_pairs == 1
    assert result.coverage.eligible_pairs + result.coverage.excluded_pairs == 1
    assert result.coverage.missing_category_pairs == 1
    assert result.coverage.fewer_than_two_pairs == 1
    assert result.coverage.missing_metric_pairs == 1
    assert result.coverage.invalid_metric_pairs == 1


def test_macro_category_above_one_excludes_without_partial_average():
    fair = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=0)
    above = HorizonWaits(TriageCategory.BLACK, 2, 1.0, 0.4)
    object.__setattr__(above, "gini", 1.1)
    fair_waits = tuple(
        above if item.category is TriageCategory.BLACK else item
        for item in fair.horizon_waits
    )
    fair = RunRecord(
        SCHEMA_VERSION, "s", "h", 0, "fair_wait", 8, 0, 1.0, (), fair_waits
    )
    greedy = _macro_record("greedy", seed=0)

    result = summarize_macro_horizon_gini(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    assert result.differences == ()
    assert result.coverage.invalid_metric_pairs == 1


def test_macro_duplicate_records_for_each_requested_policy_raise():
    fair = _macro_record("fair_wait", seed=0)
    fair_duplicate = _macro_record("fair_wait", seed=0)
    with pytest.raises(ValueError, match="fair_wait"):
        classify_macro_pairs((fair, fair_duplicate), "s", "fair_wait", "greedy")

    greedy = _macro_record("greedy", seed=1)
    greedy_duplicate = _macro_record("greedy", seed=1)
    with pytest.raises(ValueError, match="greedy"):
        classify_macro_pairs((greedy, greedy_duplicate), "s", "fair_wait", "greedy")


def test_macro_simultaneous_spec_name_and_hash_mismatch_is_excluded():
    fair = _macro_record("fair_wait", seed=0, spec_hash="hash-a")
    fair = RunRecord(
        SCHEMA_VERSION,
        "different-s",
        "hash-a",
        0,
        "fair_wait",
        8,
        0,
        1.0,
        (),
        fair.horizon_waits,
    )
    greedy = _macro_record("greedy", seed=0, spec_hash="hash-b")

    result = summarize_macro_horizon_gini(
        (fair, greedy),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    assert result.differences == ()
    assert result.coverage.pair_identity_mismatch_pairs == 1


def test_macro_missing_fair_wait_role_is_excluded():
    greedy = _macro_record("greedy", ginis=(0.2, 0.3, 0.4, 0.5), seed=0)

    forward_classifications = classify_macro_pairs(
        (greedy,),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
    )
    reverse_classifications = classify_macro_pairs(
        (greedy,),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
    )

    assert len(forward_classifications) == 1
    assert forward_classifications == reverse_classifications
    assert forward_classifications[0].eligibility.reason == "missing_policy_record"
    assert not forward_classifications[0].eligibility.eligible
    assert forward_classifications[0].difference is None


def test_macro_missing_greedy_role_is_excluded():
    fair = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=0)

    forward_result = summarize_macro_horizon_gini(
        (fair,),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    reverse_result = summarize_macro_horizon_gini(
        reversed((fair,)),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )

    assert forward_result.differences == ()
    assert forward_result.coverage.eligible_pairs == 0
    assert forward_result.coverage.excluded_pairs == 1
    assert forward_result.coverage.missing_record_pairs == 1
    assert reverse_result.differences == forward_result.differences
    assert reverse_result.coverage == forward_result.coverage


def test_macro_unrelated_policy_record_is_ignored_deterministically():
    fair = _macro_record("fair_wait", ginis=(0.1, 0.2, 0.3, 0.4), seed=0)
    greedy = _macro_record("greedy", ginis=(0.2, 0.3, 0.4, 0.5), seed=0)
    unrelated = _macro_record("unexpected", ginis=(1.0, 1.0, 1.0, 1.0), seed=0)

    forward = summarize_macro_horizon_gini(
        (fair, greedy, unrelated),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    reverse = summarize_macro_horizon_gini(
        reversed((fair, greedy, unrelated)),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )

    assert forward.differences == pytest.approx((-0.1,))
    assert forward.coverage.eligible_pairs == 1
    assert forward.coverage.excluded_pairs == 0
    assert reverse.differences == forward.differences
    assert reverse.coverage == forward.coverage


def test_macro_unexpected_policy_replaces_fair_wait_without_partial_difference():
    greedy = _macro_record("greedy", ginis=(0.2, 0.3, 0.4, 0.5), seed=0)
    unexpected = _macro_record("unexpected", ginis=(0.0, 0.0, 0.0, 0.0), seed=0)

    forward = summarize_macro_horizon_gini(
        (greedy, unexpected),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )
    reverse = summarize_macro_horizon_gini(
        reversed((greedy, unexpected)),
        "s",
        "fair_wait",
        "greedy",
        expected_seeds=(0,),
        min_pairs=1,
    )

    assert forward.differences == ()
    assert forward.coverage.expected_pairs == 1
    assert forward.coverage.eligible_pairs == 0
    assert forward.coverage.excluded_pairs == 1
    assert forward.coverage.missing_record_pairs == 1
    assert reverse.differences == forward.differences
    assert reverse.coverage == forward.coverage


@pytest.mark.parametrize("module", GRIDS)
def test_a_bad_stay_is_refused_before_anything_runs(module, tmp_path, capsys):
    out = tmp_path / "bad.jsonl"
    args = ["run", "--out", str(out), "--seeds", "1", "--stay-minutes", "0"]

    assert module.main(args) == 2
    assert not out.exists()
    assert "stay_minutes" in capsys.readouterr().err


@pytest.mark.parametrize("module", GRIDS)
def test_run_with_a_stay_records_the_stay_hash(module, tmp_path):
    out = tmp_path / "stay.jsonl"
    args = ["run", "--out", str(out), "--seeds", "1", "--stay-minutes", "60"]

    assert module.main(args) == 0
    specs = module.grid_specs(stay_minutes=60.0)
    records = tuple(read_records(out))
    assert records
    assert all(r.spec_hash == spec_hash(specs[r.spec_name]) for r in records)


@pytest.mark.parametrize("module", GRIDS)
def test_summarize_takes_a_metric(module, tmp_path, capsys):
    out = tmp_path / "plain.jsonl"
    assert module.main(["run", "--out", str(out), "--seeds", "3"]) == 0
    capsys.readouterr()

    args = ["summarize", str(out), "--metric", "total_wait", "--min-pairs", "1"]
    assert module.main(args) == 0
    assert "metric: total_wait" in capsys.readouterr().out
    with pytest.raises(SystemExit) as stop:
        module.main(["summarize", str(out), "--metric", "nope"])
    assert stop.value.code == 2
