from types import SimpleNamespace

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    METRIC_NAMES,
    metric_by_name,
    paired_differences,
    total_horizon_wait,
)
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.benchmark.storage import read_records

GRIDS = [grid, grid_specialty]


def _record(*pairs):
    items = tuple(SimpleNamespace(count=c, mean_wait=w) for c, w in pairs)
    return SimpleNamespace(horizon_waits=items)


def test_total_horizon_wait_is_count_times_mean_summed():
    # 2 * 5.0 + 3 * 1.0, worked out by hand.
    assert total_horizon_wait(_record((2, 5.0), (3, 1.0))) == 13.0


def test_total_horizon_wait_is_none_without_horizon_waits():
    assert total_horizon_wait(_record()) is None


def test_every_metric_name_resolves_and_an_unknown_one_is_rejected():
    for name in METRIC_NAMES:
        assert callable(metric_by_name(name))
    with pytest.raises(ValueError, match="unknown metric"):
        metric_by_name("nope")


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
