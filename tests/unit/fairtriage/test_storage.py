import json
from dataclasses import replace

import pytest

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.fairtriage.benchmark.policy import Policy
from ai_intelligence_lab.fairtriage.benchmark.records import (
    SCHEMA_VERSION,
    RunRecord,
    generation_manifest,
)
from ai_intelligence_lab.fairtriage.benchmark.runner import run_once
from ai_intelligence_lab.fairtriage.benchmark.storage import (
    from_json_dict,
    read_records,
    read_records_bytes,
    to_json_dict,
    write_generation_manifest,
    write_records,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    CategoryFairness,
    HorizonWaits,
)
from ai_intelligence_lab.fairtriage.scenarios.generator import ScenarioSpec
from ai_intelligence_lab.fairtriage.transport.priority import fifo

# 6 casualties for 2 beds, so some categories end with nobody transported.
_SCARCE = ScenarioSpec(
    casualties=6,
    hospitals=2,
    beds_per_hospital=1,
    ambulances=2,
    junctions=4,
    extra_roads=0,
)
_POLICIES = (
    Policy("greedy", greedy_allocate),
    Policy("greedy_fifo", greedy_allocate, priority=fifo),
)


def _records():
    return [
        run_once("scarce", _SCARCE, seed, policy)
        for seed in range(5)
        for policy in _POLICIES
    ]


def test_missing_and_malformed_optional_fields_remain_distinct(tmp_path):
    path = tmp_path / "missing-fields.jsonl"
    record = RunRecord(
        SCHEMA_VERSION,
        "sparse",
        "h",
        0,
        "greedy",
        1,
        1,
        5.0,
        (
            CategoryFairness(
                TriageCategory.RED,
                1,
                0,
                None,
                None,
                None,
                None,
                None,
                None,
            ),
        ),
        (HorizonWaits(TriageCategory.RED, 1, 2.0, None),),
        1500.0,
    )

    assert write_records(path, [record]) == 1
    (loaded,) = read_records(path)

    assert loaded.categories[0].mean_wait is None
    assert loaded.categories[0].gini is None
    assert loaded.horizon_waits[0].gini is None

    payload = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    payload["categories"][0]["mean_wait"] = "missing"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="line 1"):
        read_records(path)


def test_records_read_back_equal_to_what_was_written(tmp_path):
    path = tmp_path / "runs.jsonl"
    records = _records()
    assert any(item.mean_wait is None for r in records for item in r.categories)

    assert write_records(path, records) == len(records)

    assert list(read_records(path)) == records
    assert read_records_bytes(path.read_bytes(), source=str(path)) == tuple(records)


@pytest.mark.parametrize(
    "data",
    [
        b"{not json}\n",
        b'{"categories": [], "future_extension": 1e999}\n',
        b'{"categories": [], "future_extension": NaN}\n',
        b"\xff\n",
    ],
)
def test_path_and_bytes_readers_preserve_malformed_input_behavior(tmp_path, data):
    path = tmp_path / "malformed.jsonl"
    path.write_bytes(data)

    with pytest.raises((ValueError, UnicodeDecodeError)) as path_error:
        read_records(path)
    with pytest.raises((ValueError, UnicodeDecodeError)) as bytes_error:
        read_records_bytes(data, source=str(path))

    assert type(bytes_error.value) is type(path_error.value)
    assert str(bytes_error.value) == str(path_error.value)


def test_bytes_reader_requires_bytes():
    with pytest.raises(TypeError, match="record data must be bytes"):
        read_records_bytes(bytearray())


def test_historical_sparse_gini_zero_remains_readable_without_rewriting(tmp_path):
    legacy_row = CategoryFairness(TriageCategory.RED, 1, 1, 2.0, 2.0, 2.0, 0.0)
    record = RunRecord(SCHEMA_VERSION, "legacy", "h", 0, "p", 1, 1, 5.0, (legacy_row,))
    payload = to_json_dict(record)
    payload["future_extension"] = 1.25
    del payload["horizon_waits"], payload["horizon"]
    del payload["categories"][0]["mean_to_hospital"]
    del payload["categories"][0]["worst_to_hospital"]
    path = tmp_path / "legacy.jsonl"
    path.write_text(json.dumps(payload) + "\n", encoding="utf-8")

    (loaded,) = read_records(path)

    assert loaded.categories[0].transported == 1
    assert loaded.categories[0].gini == 0.0
    assert loaded.horizon == 0.0
    assert loaded.horizon_waits == ()


def test_overflowed_float_in_unknown_extension_is_rejected_with_line_number(tmp_path):
    path = tmp_path / "bad-extension.jsonl"
    path.write_text('{"categories": [], "future_extension": 1e999}\n', encoding="utf-8")

    with pytest.raises(ValueError, match="line 1"):
        read_records(path)


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_standard_json_constants_are_rejected_with_line_number(tmp_path, token):
    record = run_once("scarce", _SCARCE, seed=1, policy=_POLICIES[0])
    path = tmp_path / "bad.jsonl"
    write_records(path, [record])
    good_line = path.read_text(encoding="utf-8")
    payload = to_json_dict(record)
    raw = json.dumps(payload).replace(
        f'"end_time": {payload["end_time"]}', f'"end_time": {token}'
    )
    path.write_text(good_line + raw + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="line 2"):
        read_records(path)


def test_write_records_refuses_non_finite_json_tokens(tmp_path, monkeypatch):
    record = run_once("scarce", _SCARCE, seed=1, policy=_POLICIES[0])
    bad_dict = to_json_dict(record)
    bad_dict["end_time"] = float("nan")
    monkeypatch.setattr(
        "ai_intelligence_lab.fairtriage.benchmark.storage.to_json_dict",
        lambda _r: bad_dict,
    )
    path = tmp_path / "nan.jsonl"

    with pytest.raises(ValueError, match="Out of range float"):
        write_records(path, [record])


@pytest.mark.parametrize(
    "bad_fields",
    [
        {"schema_version": True},
        {"schema_version": 1.0},
        {"seed": True},
        {"seed": 1.0},
        {"seed": -1},
        {"served": False},
        {"served": 1.5},
        {"unserved_total": True},
        {"end_time": float("nan")},
        {"end_time": float("inf")},
        {"end_time": -1.0},
        {"end_time": True},
        {"horizon": float("nan")},
        {"horizon": float("inf")},
        {"horizon": -0.1},
        {"horizon": False},
    ],
)
def test_run_record_and_json_dict_reject_invalid_types_and_values(bad_fields):
    record = run_once("scarce", _SCARCE, seed=1, policy=_POLICIES[0])
    payload = to_json_dict(record)
    payload.update(bad_fields)

    with pytest.raises(ValueError):
        from_json_dict(payload)
    with pytest.raises(ValueError):
        replace(record, **bad_fields)


def test_a_line_from_before_the_horizon_fields_reads_with_defaults(tmp_path):
    record = run_once("scarce", _SCARCE, seed=1, policy=_POLICIES[0])
    path = tmp_path / "old.jsonl"
    write_records(path, [record])
    row = json.loads(path.read_text(encoding="utf-8"))
    del row["horizon_waits"], row["horizon"]
    path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    (old,) = read_records(path)

    assert old.horizon_waits == ()
    assert old.horizon == 0.0


def test_fixed_quota_generation_manifest_writes_canonical_json(tmp_path):
    spec = ScenarioSpec(casualties=8)
    quotas = {
        TriageCategory.RED: 2,
        TriageCategory.YELLOW: 2,
        TriageCategory.GREEN: 2,
        TriageCategory.BLACK: 2,
    }

    manifest = generation_manifest("balanced", spec, 61, fixed_quotas=quotas)
    path = tmp_path / "generation.jsonl"
    write_generation_manifest(path, manifest)

    encoded = json.loads(path.read_text(encoding="utf-8"))
    assert encoded["schema"] == "fairtriage.generation-manifest"
    assert encoded["generation"]["mode"] == "fixed_quota"
    assert encoded["generation"]["quotas"] == {
        "RED": 2,
        "YELLOW": 2,
        "GREEN": 2,
        "BLACK": 2,
    }
    assert encoded["seed"] == 61

    with pytest.raises(FileExistsError):
        write_generation_manifest(path, manifest)


def test_an_existing_file_is_never_overwritten(tmp_path):
    path = tmp_path / "runs.jsonl"
    path.write_text("keep\n", encoding="utf-8")

    with pytest.raises(FileExistsError):
        write_records(path, _records())

    assert path.read_text(encoding="utf-8") == "keep\n"


def test_a_bad_line_is_reported_with_its_number(tmp_path):
    path = tmp_path / "runs.jsonl"
    write_records(path, _records()[:2])
    with path.open("a", encoding="utf-8") as handle:
        handle.write("{not json}\n")

    with pytest.raises(ValueError, match="line 3"):
        read_records(path)


def test_blank_lines_are_skipped(tmp_path):
    path = tmp_path / "runs.jsonl"
    records = _records()[:2]
    write_records(path, records)
    text = path.read_text(encoding="utf-8")
    path.write_text(f"\n{text}\n\n", encoding="utf-8")

    assert list(read_records(path)) == records
