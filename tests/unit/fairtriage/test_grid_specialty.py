from dataclasses import replace

import pytest

import ai_intelligence_lab.fairtriage.benchmark.grid_specialty as grid_specialty_module
from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import (
    COMPARISONS,
    GREEDY,
    GREEDY_FIFO,
    OPTIMAL,
    OPTIMAL_FIFO,
    format_table,
    grid_policies,
    grid_specs,
    main,
    run_grid,
    summarize,
)


def test_manifest_selected_spec_filter_executes_only_selected_specialty_cells():
    from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

    selected = ("b1_a2_w0", "b2_a3_w60")
    quotas = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 3,
        TriageCategory.GREEN: 3,
        TriageCategory.BLACK: 3,
    }
    records = run_grid(range(1), fixed_quotas=quotas, selected_specs=selected)
    assert {record.spec_name for record in records} == set(selected)
    assert len(records) == len(selected) * 4


def test_fixed_quota_global_mapping_is_propagated_across_specialty_specs():
    from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

    quotas = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 3,
        TriageCategory.GREEN: 3,
        TriageCategory.BLACK: 3,
    }
    records = run_grid(range(1), fixed_quotas=quotas)
    assert records
    for record in records:
        assert sum(item.transported + item.unserved for item in record.categories) == 12


@pytest.fixture(scope="module")
def records():
    return run_grid(range(2))


def test_every_cell_has_one_specialty_hospital_for_a_quarter_of_casualties():
    for spec in grid_specs().values():
        assert spec.special_hospitals == 1
        assert spec.special_need_share == 0.25


def test_the_four_policies_keep_their_order():
    assert list(grid_policies()) == [GREEDY, GREEDY_FIFO, OPTIMAL, OPTIMAL_FIFO]


def test_every_cell_runs_four_policies_on_every_seed(records):
    seen = {(r.spec_name, r.seed, r.policy_name) for r in records}

    assert len(records) == 36 * 4 * 2
    assert len(seen) == len(records)


def test_summarize_keeps_the_existing_output_shape(records):
    rows = summarize(records, min_pairs=1)
    table = format_table(rows)

    assert len(rows) == len(COMPARISONS) * 36
    assert {(row.first, row.second) for row in rows} == set(COMPARISONS)
    assert table.splitlines()[0] == (
        "comparison | cell | n mean low high share_pos share_neg"
    )
    assert len(table.splitlines()) == len(rows) + 1


def test_run_then_summarize_through_the_command_line(tmp_path, capsys):
    out = tmp_path / "runs" / "specialty.jsonl"

    assert main(["run", "--out", str(out), "--seeds", "3"]) == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 36 * 4 * 3
    assert main(["summarize", str(out), "--min-pairs", "1"]) == 0

    assert "optimal-greedy | b1_a2_w0" in capsys.readouterr().out


def test_an_existing_output_file_is_not_overwritten(tmp_path):
    out = tmp_path / "specialty.jsonl"
    out.write_text("keep\n", encoding="utf-8")

    assert main(["run", "--out", str(out), "--seeds", "3"]) == 1
    assert out.read_text(encoding="utf-8") == "keep\n"


def test_specialty_grid_exposes_explicit_seed_coverage(records):
    rows = summarize(records, min_pairs=1, expected_seeds=(0, 1))

    assert len(rows) == len(COMPARISONS) * 36
    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs == 2 for row in rows)


def test_specialty_grid_unknown_manifest_has_none_ratios(records):
    rows = summarize(records, min_pairs=1)

    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs is None for row in rows)
    assert all(row.coverage.record_pair_coverage is None for row in rows)


def test_specialty_grid_zero_valid_pairs_is_unavailable(records):
    name = next(iter(grid_specs()))
    sparse = tuple(
        replace(record, categories=()) if record.spec_name == name else record
        for record in records
    )

    rows = summarize(
        sparse,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=(0, 1),
    )

    assert all(row.status == "unavailable" for row in rows if row.cell == name)
    assert all(row.summary is None for row in rows if row.cell == name)


def test_specialty_grid_non_finite_metric_is_not_usable(records, monkeypatch):
    name = next(iter(grid_specs()))
    monkeypatch.setattr(
        grid_specialty_module,
        "metric_by_name",
        lambda _name: lambda r: float("inf") if r.spec_name == name else 0.0,
    )

    rows = summarize(
        records,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=(0, 1),
    )

    assert all(row.status == "unavailable" for row in rows if row.cell == name)


def test_specialty_grid_insufficient_pairs_are_insufficient_not_unavailable(records):
    rows = summarize(records, min_pairs=100, expected_seeds=(0, 1))

    assert len(rows) == len(COMPARISONS) * 36
    assert all(row.status == "insufficient_pairs" for row in rows)


def test_specialty_grid_duplicate_record_remains_strict(records):
    duplicate = (*tuple(records), next(iter(records)))

    with pytest.raises(ValueError, match="two records"):
        summarize(duplicate, min_pairs=1, expected_seeds=(0, 1))


def test_specialty_grid_missing_record_keeps_comparison_visible(records):
    first, second = COMPARISONS[0]
    name = next(iter(grid_specs()))
    sparse = tuple(
        record
        for record in records
        if not (
            record.spec_name == name
            and record.seed == 0
            and record.policy_name == first
        )
    )

    rows = summarize(sparse, min_pairs=1, expected_seeds=(0, 1))
    row = next(
        row
        for row in rows
        if row.cell == name and row.first == first and row.second == second
    )

    assert row.status == "available"
    assert row.coverage is not None
    assert row.coverage.missing_record_first == 1
