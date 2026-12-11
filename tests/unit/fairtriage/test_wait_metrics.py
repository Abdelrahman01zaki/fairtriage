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
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    CategoryFairness,
    HorizonWaits,
)

GRIDS = [grid, grid_specialty]
GRID_MODULES = [grid, grid_specialty, grid_repositioning]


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

    assert METRIC_NAMES == ("red_served", "red_wait", "black_wait", "total_wait")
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
