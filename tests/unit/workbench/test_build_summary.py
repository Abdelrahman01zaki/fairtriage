import json
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.storage import write_records
from ai_intelligence_lab.workbench.build_summary import build_summary, main

SEEDS = 8


@pytest.fixture(scope="module")
def saved(tmp_path_factory):
    folder = tmp_path_factory.mktemp("runs")
    plain = folder / "plain.jsonl"
    specialty = folder / "specialty.jsonl"
    write_records(plain, grid.run_grid(range(SEEDS)))
    write_records(specialty, grid_specialty.run_grid(range(SEEDS)))
    return plain, specialty


def test_every_cell_of_every_comparison_is_present(saved):
    plain, specialty = saved

    data = build_summary(plain, specialty, min_pairs=1)

    plain_block = data["grids"]["plain"]["comparisons"]
    specialty_block = data["grids"]["specialty"]["comparisons"]
    assert len(plain_block) == 1
    assert len(specialty_block) == len(grid_specialty.COMPARISONS)
    for comparison in plain_block:
        assert [c["cell"] for c in comparison["cells"]] == list(grid.grid_specs())
    for comparison in specialty_block:
        names = list(grid_specialty.grid_specs())
        assert [c["cell"] for c in comparison["cells"]] == names


def test_each_source_is_named_by_its_sha256_and_counts(saved):
    plain, specialty = saved

    data = build_summary(plain, specialty, min_pairs=1)

    plain_source = data["grids"]["plain"]["source"]
    specialty_source = data["grids"]["specialty"]["source"]
    assert plain_source["sha256"] == grid.file_digest(plain)
    assert specialty_source["sha256"] == grid.file_digest(specialty)
    assert plain_source["records"] == 36 * 2 * SEEDS
    assert specialty_source["records"] == 36 * 4 * SEEDS
    assert plain_source["seeds"] == SEEDS
    assert specialty_source["seeds"] == SEEDS


def test_the_summary_is_plain_json_and_repeatable(saved):
    plain, specialty = saved

    first = build_summary(plain, specialty, min_pairs=1)
    second = build_summary(plain, specialty, min_pairs=1)

    assert json.loads(json.dumps(first)) == first
    assert first == second


def test_main_writes_the_file_and_refuses_to_overwrite_it(saved, tmp_path: Path):
    plain, specialty = saved
    out = tmp_path / "summary.json"
    args = [
        "--plain",
        str(plain),
        "--specialty",
        str(specialty),
        "--out",
        str(out),
        "--min-pairs",
        "1",
    ]

    assert main(args) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["min_pairs"] == 1
    assert main(args) == 1
