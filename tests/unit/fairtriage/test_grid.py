from dataclasses import replace

import pytest

import ai_intelligence_lab.fairtriage.benchmark.grid as grid_module
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    metric_by_name,
    total_horizon_wait,
)
from ai_intelligence_lab.fairtriage.benchmark.grid import (
    FIRST_COME,
    TRIAGE,
    cell_name,
    file_digest,
    format_table,
    grid_specs,
    main,
    run_grid,
    summarize,
)
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.runner import Experiment, run_experiment
from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.scenarios.generator import FixedQuotaConfig, ScenarioSpec
from ai_intelligence_lab.fairtriage.fairness.metrics import HorizonWaits


def test_manifest_selected_spec_filter_executes_only_selected_cells():
    selected = ("b1_a2_w0", "b2_a3_w60")
    quotas = {
        name: FixedQuotaConfig(tuple((category, 3) for category in TriageCategory))
        for name in selected
    }
    records = run_grid(range(1), fixed_quotas=quotas, selected_specs=selected)
    assert {record.spec_name for record in records} == set(selected)
    assert len(records) == len(selected) * 2


def test_fixed_quota_per_spec_mapping_is_propagated_across_equal_casualty_cells():
    quotas = {
        name: FixedQuotaConfig(tuple((category, 3) for category in TriageCategory))
        for name in grid_specs()
    }
    records = run_grid(range(1), fixed_quotas=quotas)
    assert records
    for record in records:
        assert sum(item.transported + item.unserved for item in record.categories) == 12


@pytest.fixture(scope="module")
def records():
    return run_grid(range(3))


def test_run_experiment_propagates_fixed_quotas():
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }
    spec = ScenarioSpec(casualties=8)

    records = run_experiment(
        Experiment(
            {"balanced": spec},
            (9, 10),
            {"greedy": Policy("greedy", greedy_allocate)},
        ),
        fixed_quotas=quotas,
    )

    assert len(records) == 2
    for record in records:
        assert sum(item.transported + item.unserved for item in record.categories) == 8


def test_fixed_quota_grid_execution_is_supported_without_cli_change():
    quotas = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 3,
        TriageCategory.GREEN: 3,
        TriageCategory.BLACK: 3,
    }

    records = run_grid(range(2), fixed_quotas=quotas)

    assert len(records) == 36 * 2 * 2
    for record in records:
        counts = {
            item.category: item.transported + item.unserved
            for item in record.categories
        }
        assert counts == {
            TriageCategory.RED: 3,
            TriageCategory.YELLOW: 3,
            TriageCategory.GREEN: 3,
            TriageCategory.BLACK: 3,
        }


def test_the_grid_has_36_distinct_cells():
    assert len(grid_specs()) == 36


def test_every_cell_name_describes_its_spec():
    for name, spec in grid_specs().items():
        expected = cell_name(
            spec.beds_per_hospital, spec.ambulances, spec.report_window
        )
        assert name == expected


def test_every_cell_runs_both_policies_on_every_seed(records):
    seen = {(r.spec_name, r.seed, r.policy_name) for r in records}

    assert len(records) == 36 * 2 * 3
    assert len(seen) == len(records)
    assert {r.policy_name for r in records} == {TRIAGE, FIRST_COME}


def test_summarize_gives_one_row_per_cell_with_the_existing_output_shape(records):
    rows = summarize(records, min_pairs=1)
    table = format_table(rows)

    assert [row.cell for row in rows] == list(grid_specs())
    assert table.splitlines()[0] == "cell | n mean low high share_pos share_neg"
    assert len(table.splitlines()) == len(grid_specs()) + 1


def test_run_then_summarize_through_the_command_line(tmp_path, capsys):
    out = tmp_path / "runs" / "grid.jsonl"

    assert main(["run", "--out", str(out), "--seeds", "3"]) == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 36 * 2 * 3
    assert main(["summarize", str(out), "--min-pairs", "1"]) == 0

    assert "b1_a2_w0" in capsys.readouterr().out


def test_the_same_run_twice_gives_byte_identical_files(tmp_path):
    first, second = tmp_path / "a.jsonl", tmp_path / "b.jsonl"

    main(["run", "--out", str(first), "--seeds", "3"])
    main(["run", "--out", str(second), "--seeds", "3"])

    assert file_digest(first) == file_digest(second)


def test_an_existing_output_file_is_not_overwritten(tmp_path):
    out = tmp_path / "grid.jsonl"
    out.write_text("keep\n", encoding="utf-8")

    assert main(["run", "--out", str(out), "--seeds", "3"]) == 1
    assert out.read_text(encoding="utf-8") == "keep\n"


def test_plain_grid_exposes_explicit_expected_seed_coverage(records):
    rows = summarize(records, min_pairs=1, expected_seeds=(0, 1, 2))

    assert len(rows) == len(grid_specs())
    assert all(row.status == "available" for row in rows)
    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs == 3 for row in rows)
    assert all(row.coverage.complete_record_pairs == 3 for row in rows)
    assert all(row.coverage.valid_metric_pairs == 3 for row in rows)


def test_plain_grid_unknown_manifest_has_unavailable_ratios(records):
    rows = summarize(records, min_pairs=1)

    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs is None for row in rows)
    assert all(row.coverage.record_pair_coverage is None for row in rows)
    assert all(row.coverage.valid_pair_coverage is None for row in rows)


def test_plain_grid_empty_manifest_has_unavailable_ratios(records):
    rows = summarize((), min_pairs=1, expected_seeds=())

    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs == 0 for row in rows)
    assert all(row.coverage.record_pair_coverage is None for row in rows)


def test_plain_grid_missing_record_stays_sparse_and_visible(records):
    name = next(iter(grid_specs()))
    sparse = tuple(
        record
        for record in records
        if not (
            record.spec_name == name
            and record.seed == 0
            and record.policy_name == TRIAGE
        )
    )

    rows = summarize(sparse, min_pairs=1, expected_seeds=(0, 1, 2))
    row = next(row for row in rows if row.cell == name)

    assert row.status == "available"
    assert row.coverage is not None
    assert row.coverage.missing_record_first == 1


def test_plain_grid_zero_valid_pairs_is_unavailable(records):
    name = next(iter(grid_specs()))
    sparse = tuple(
        replace(record, categories=()) if record.spec_name == name else record
        for record in records
    )

    rows = summarize(
        sparse,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=(0, 1, 2),
    )
    row = next(row for row in rows if row.cell == name)

    assert row.status == "unavailable"
    assert row.summary is None
    assert row.coverage is not None
    assert row.coverage.valid_metric_pairs == 0


def test_plain_grid_insufficient_valid_pairs_is_not_absent(records):
    rows = summarize(records, min_pairs=10, expected_seeds=(0, 1, 2))

    assert len(rows) == len(grid_specs())
    assert all(row.status == "insufficient_pairs" for row in rows)


def test_plain_grid_arbitrary_seed_manifest_is_explicit(records):
    sparse = tuple(record for record in records if record.seed in (0, 2))
    rows = summarize(sparse, min_pairs=1, expected_seeds=(0, 2))

    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs == 2 for row in rows)


def test_plain_grid_missing_plus_invalid_is_distinguished(records, monkeypatch):
    name = next(iter(grid_specs()))
    real_measure = metric_by_name("red_gini")
    sparse = tuple(
        replace(record, categories=())
        if record.spec_name == name
        and record.seed == 0
        and record.policy_name == TRIAGE
        else record
        for record in records
    )

    def fake_measure(record):
        if (
            record.spec_name == name
            and record.seed == 0
            and record.policy_name == FIRST_COME
        ):
            return float("inf")
        return real_measure(record)

    monkeypatch.setattr(grid_module, "metric_by_name", lambda _name: fake_measure)

    rows = summarize(
        sparse,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=(0, 1, 2),
    )
    row = next(row for row in rows if row.cell == name)

    assert row.status == "unavailable"
    assert row.coverage is not None
    assert row.coverage.missing_metric_first == 1
    assert row.coverage.invalid_metric_second == 1


def test_plain_grid_overflow_difference_is_unavailable_but_metric_is_valid(
    records, monkeypatch
):
    name = next(iter(grid_specs()))

    def fake_measure(record):
        if record.spec_name != name:
            return 0.0
        return 1e308 if record.policy_name == TRIAGE else -1e308

    monkeypatch.setattr(grid_module, "metric_by_name", lambda _name: fake_measure)

    rows = summarize(
        records,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=(0, 1, 2),
    )
    row = next(row for row in rows if row.cell == name)

    assert row.status == "unavailable"
    assert row.summary is None
    assert row.coverage is not None
    assert row.coverage.valid_metric_pairs == 3


def test_plain_grid_real_derived_overflow_is_unavailable(records):
    name = next(iter(grid_specs()))
    overflowing_waits = (
        HorizonWaits(TriageCategory.RED, 2, 1e308, 0.0),
    )
    overflowing_records = tuple(
        replace(record, horizon_waits=overflowing_waits)
        if record.spec_name == name
        else record
        for record in records
    )

    overflowing_record = next(
        record
        for record in overflowing_records
        if record.spec_name == name
        and record.seed == 0
        and record.policy_name == TRIAGE
    )
    with pytest.raises(OverflowError):
        total_horizon_wait(overflowing_record)

    rows = summarize(
        overflowing_records,
        min_pairs=1,
        metric="total_wait",
        expected_seeds=(0, 1, 2),
    )
    row = next(row for row in rows if row.cell == name)

    assert row.status == "unavailable"
    assert row.summary is None
    assert row.coverage is not None
    assert row.coverage.valid_metric_pairs == 0
    assert row.coverage.invalid_metric_first == 3
    assert row.coverage.invalid_metric_second == 3


def test_plain_grid_does_not_swallow_unrelated_runtime_errors(records, monkeypatch):
    def broken_measure(_record):
        raise RuntimeError("unrelated programming error")

    monkeypatch.setattr(grid_module, "metric_by_name", lambda _name: broken_measure)

    with pytest.raises(RuntimeError, match="unrelated programming error"):
        summarize(records, min_pairs=1, metric="red_gini")


def test_plain_grid_single_overflow_pair_is_not_silently_dropped(records, monkeypatch):
    name = next(iter(grid_specs()))

    def fake_measure(record):
        if record.spec_name != name:
            return 0.0
        if record.seed == 0:
            return 1e308 if record.policy_name == TRIAGE else -1e308
        return 1.0 if record.policy_name == TRIAGE else 0.0

    monkeypatch.setattr(grid_module, "metric_by_name", lambda _name: fake_measure)

    rows = summarize(records, min_pairs=2, metric="red_gini", expected_seeds=(0, 1, 2))
    row = next(row for row in rows if row.cell == name)

    assert row.status == "unavailable"
    assert row.summary is None


def test_plain_grid_duplicate_record_remains_strict(records):
    duplicate = (*tuple(records), next(iter(records)))

    with pytest.raises(ValueError, match="two records"):
        summarize(duplicate, min_pairs=1, expected_seeds=(0, 1, 2))
