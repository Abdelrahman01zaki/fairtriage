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
