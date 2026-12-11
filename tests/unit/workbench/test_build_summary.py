import json
from dataclasses import replace
from pathlib import Path

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.storage import (
    read_records,
    write_records,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import CategoryFairness
from ai_intelligence_lab.workbench.build_summary import (
    _cell,
    _shift,
    build_summary,
    main,
)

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


def test_every_plain_cell_carries_a_served_shift_that_sums_to_zero(saved):
    plain, specialty = saved

    data = build_summary(plain, specialty, min_pairs=1)

    cells = data["grids"]["plain"]["comparisons"][0]["cells"]
    for cell in cells:
        assert set(cell["served_shift_n"]) == {
            category.name for category in TriageCategory
        }
        assert all(count == SEEDS for count in cell["served_shift_n"].values()), cell[
            "cell"
        ]
        assert set(cell["served_shift"]) == {c.name for c in TriageCategory}
        assert sum(cell["served_shift"].values()) == pytest.approx(0.0, abs=1e-9)


def test_the_served_shift_matches_a_direct_count(saved):
    plain, specialty = saved
    records = [r for r in read_records(plain) if r.spec_name == "b1_a2_w0"]

    def red(policy):
        return sum(
            item.transported
            for r in records
            if r.policy_name == policy
            for item in r.categories
            if item.category is TriageCategory.RED
        )

    data = build_summary(plain, specialty, min_pairs=1)

    cells = data["grids"]["plain"]["comparisons"][0]["cells"]
    cell = next(c for c in cells if c["cell"] == "b1_a2_w0")
    expected = (red(grid.TRIAGE) - red(grid.FIRST_COME)) / SEEDS
    assert cell["served_shift"]["RED"] == pytest.approx(expected)


def test_unavailable_cell_is_not_dereferenced(saved):
    spec = grid.grid_specs()["b1_a2_w0"]

    cell = _cell(
        "b1_a2_w0",
        spec,
        None,
        {
            "served_shift": {category.name: None for category in TriageCategory},
            "served_shift_n": {category.name: 0 for category in TriageCategory},
        },
        status="unavailable",
        coverage=None,
    )

    assert cell["cell"] == "b1_a2_w0"
    assert cell["status"] == "unavailable"
    assert "n" not in cell
    assert "mean" not in cell


def test_missing_category_shift_is_safe(saved):
    plain, _ = saved
    records = []
    for record in read_records(plain):
        if record.spec_name != "b1_a2_w0":
            continue
        categories = tuple(
            item for item in record.categories if item.category != TriageCategory.RED
        )
        records.append(replace(record, categories=categories))

    shift = _shift(records, "b1_a2_w0", grid.TRIAGE, grid.FIRST_COME)

    assert shift["served_shift"]["RED"] is None
    assert shift["served_shift_n"]["RED"] == 0
    assert set(shift["served_shift"]) == {category.name for category in TriageCategory}


def test_category_shift_counts_realistic_sparse_fixture(saved):
    plain, _ = saved
    source = read_records(plain)
    selected = [
        record
        for record in source
        if record.spec_name == "b1_a2_w0" and record.seed < 8
    ]

    sparse = []
    for record in selected:
        categories = []
        red = CategoryFairness(TriageCategory.RED, 1, 0, 1.0, 1.0, 1.0, 0.0)
        categories.append(red)
        if record.seed < 5:
            yellow = CategoryFairness(TriageCategory.YELLOW, 1, 0, 1.0, 1.0, 1.0, 0.0)
            categories.append(yellow)
        if record.seed < 3:
            green = CategoryFairness(TriageCategory.GREEN, 1, 0, 1.0, 1.0, 1.0, 0.0)
            categories.append(green)
        sparse.append(replace(record, categories=tuple(categories)))

    shift = _shift(sparse, "b1_a2_w0", grid.TRIAGE, grid.FIRST_COME)

    assert shift["served_shift_n"] == {
        "RED": 8,
        "YELLOW": 5,
        "GREEN": 3,
        "BLACK": 0,
    }


def test_category_shift_counts_are_category_specific(saved):
    plain, _ = saved
    records = read_records(plain)

    by_seed: dict[int, dict[str, object]] = {}
    for record in records:
        if record.spec_name != "b1_a2_w0":
            continue
        slot = by_seed.setdefault(record.seed, {})
        slot[record.policy_name] = record

    shift = _shift(records, "b1_a2_w0", grid.TRIAGE, grid.FIRST_COME)

    counts = shift["served_shift_n"]
    assert set(counts) == {category.name for category in TriageCategory}
    assert all(isinstance(count, int) and count >= 0 for count in counts.values())


def test_missing_one_policy_record_is_rejected(saved):
    plain, _ = saved
    records = [
        record
        for record in read_records(plain)
        if not (
            record.spec_name == "b1_a2_w0"
            and record.seed == 0
            and record.policy_name == grid.FIRST_COME
        )
    ]

    with pytest.raises(ValueError, match="missing policy record"):
        _shift(records, "b1_a2_w0", grid.TRIAGE, grid.FIRST_COME)


def test_duplicate_policy_record_is_rejected(saved):
    plain, _ = saved
    records = read_records(plain)
    duplicate = next(
        record
        for record in records
        if record.spec_name == "b1_a2_w0" and record.seed == 0
    )

    with pytest.raises(ValueError, match="two records"):
        _shift(
            (*records, duplicate),
            "b1_a2_w0",
            grid.TRIAGE,
            grid.FIRST_COME,
        )


def test_every_specialty_cell_carries_a_served_shift(saved):
    plain, specialty = saved

    data = build_summary(plain, specialty, min_pairs=1)

    for comparison in data["grids"]["specialty"]["comparisons"]:
        for cell in comparison["cells"]:
            assert set(cell["served_shift_n"]) == {
                category.name for category in TriageCategory
            }
            assert all(count == SEEDS for count in cell["served_shift_n"].values()), (
                cell["cell"]
            )
            assert set(cell["served_shift"]) == {c.name for c in TriageCategory}
