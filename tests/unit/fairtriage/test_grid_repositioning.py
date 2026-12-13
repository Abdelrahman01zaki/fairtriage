from dataclasses import replace
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid_repositioning as gr
from ai_intelligence_lab.fairtriage.benchmark.grid import grid_policies as plain
from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.benchmark.runner import (
    Experiment,
    run_experiment,
)

SEEDS = tuple(range(8))


def test_manifest_selected_spec_filter_executes_only_selected_repositioning_cells() -> (
    None
):
    from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

    selected = ("b1_a2_w0", "b2_a3_w60")
    quotas = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 3,
        TriageCategory.GREEN: 3,
        TriageCategory.BLACK: 3,
    }
    records = gr.run_grid(range(1), fixed_quotas=quotas, selected_specs=selected)
    assert {record.spec_name for record in records} == set(selected)
    assert len(records) == len(selected) * 3


def test_fixed_quota_global_mapping_is_propagated_across_repositioning_specs() -> None:
    from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

    quotas = {
        TriageCategory.RED: 3,
        TriageCategory.YELLOW: 3,
        TriageCategory.GREEN: 3,
        TriageCategory.BLACK: 3,
    }
    records = gr.run_grid(range(1), fixed_quotas=quotas)
    assert records
    for record in records:
        assert sum(item.transported + item.unserved for item in record.categories) == 12


@pytest.fixture(scope="module")
def records() -> tuple[RunRecord, ...]:
    return gr.run_grid(SEEDS)


def test_policy_keys_match_their_names() -> None:
    policies = gr.grid_policies()
    assert list(policies) == [gr.BASE, gr.STAY, gr.ADAPTIVE]
    assert all(key == policy.name for key, policy in policies.items())


def test_every_cell_runs_three_policies_on_every_seed(
    records: tuple[RunRecord, ...],
) -> None:
    assert len(records) == len(grid_specs()) * len(SEEDS) * 3


def test_base_policy_equals_the_official_triage_records(
    records: tuple[RunRecord, ...],
) -> None:
    official = run_experiment(
        Experiment(grid_specs(), SEEDS, {gr.BASE: plain()[gr.BASE]})
    )
    mine = tuple(r for r in records if r.policy_name == gr.BASE)
    assert mine == official


def test_summarize_keeps_the_existing_output_shape(
    records: tuple[RunRecord, ...],
) -> None:
    rows = gr.summarize(records, min_pairs=1)
    table = gr.format_table(rows)

    assert len(rows) == len(gr.COMPARISONS) * len(grid_specs())
    assert table.splitlines()[0] == (
        "comparison | cell | n mean low high share_pos share_neg"
    )
    assert len(table.splitlines()) == len(rows) + 1


def test_an_existing_output_file_is_not_overwritten(tmp_path: Path) -> None:
    out = tmp_path / "r.jsonl"
    out.write_text("x")
    assert gr.main(["run", "--out", str(out), "--seeds", "1"]) == 1


def test_repositioning_grid_exposes_explicit_seed_coverage(
    records: tuple[RunRecord, ...],
) -> None:
    rows = gr.summarize(records, min_pairs=1, expected_seeds=SEEDS)

    assert len(rows) == len(gr.COMPARISONS) * len(grid_specs())
    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs == len(SEEDS) for row in rows)


def test_repositioning_grid_unknown_manifest_has_none_ratios(
    records: tuple[RunRecord, ...],
) -> None:
    rows = gr.summarize(records, min_pairs=1)

    assert all(row.coverage is not None for row in rows)
    assert all(row.coverage.expected_pairs is None for row in rows)
    assert all(row.coverage.record_pair_coverage is None for row in rows)


def test_repositioning_grid_zero_valid_pairs_is_unavailable(
    records: tuple[RunRecord, ...],
) -> None:
    name = next(iter(grid_specs()))
    sparse = tuple(
        replace(record, categories=()) if record.spec_name == name else record
        for record in records
    )

    rows = gr.summarize(
        sparse,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=SEEDS,
    )

    assert all(row.status == "unavailable" for row in rows if row.cell == name)
    assert all(row.summary is None for row in rows if row.cell == name)


def test_repositioning_grid_non_finite_metric_is_not_usable(
    records: tuple[RunRecord, ...], monkeypatch: pytest.MonkeyPatch
) -> None:
    name = next(iter(grid_specs()))
    monkeypatch.setattr(
        gr,
        "metric_by_name",
        lambda _name: lambda r: float("-inf") if r.spec_name == name else 0.0,
    )

    rows = gr.summarize(
        records,
        min_pairs=1,
        metric="red_gini",
        expected_seeds=SEEDS,
    )

    assert all(row.status == "unavailable" for row in rows if row.cell == name)


def test_repositioning_grid_insufficient_pairs_are_insufficient_not_unavailable(
    records: tuple[RunRecord, ...],
) -> None:
    rows = gr.summarize(records, min_pairs=100, expected_seeds=SEEDS)

    assert len(rows) == len(gr.COMPARISONS) * len(grid_specs())
    assert all(row.status == "insufficient_pairs" for row in rows)


def test_repositioning_grid_duplicate_record_remains_strict(
    records: tuple[RunRecord, ...],
) -> None:
    duplicate = (*records, next(iter(records)))

    with pytest.raises(ValueError, match="two records"):
        gr.summarize(duplicate, min_pairs=1, expected_seeds=SEEDS)


def test_repositioning_grid_missing_record_keeps_sparse_cell_visible(
    records: tuple[RunRecord, ...],
) -> None:
    first, second = gr.COMPARISONS[0]
    name = next(iter(grid_specs()))
    sparse = tuple(
        record
        for record in records
        if not (
            record.spec_name == name
            and record.seed == SEEDS[0]
            and record.policy_name == first
        )
    )

    rows = gr.summarize(sparse, min_pairs=1, expected_seeds=SEEDS)
    row = next(
        row
        for row in rows
        if row.cell == name and row.first == first and row.second == second
    )

    assert row.status == "available"
    assert row.coverage is not None
    assert row.coverage.missing_record_first == 1
