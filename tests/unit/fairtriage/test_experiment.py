import json

import pytest

import ai_intelligence_lab.fairtriage.benchmark.experiment as experiment_module


def valid_manifest(tmp_path, output_name="bundle"):
    return {
        "schema": "fairtriage.experiment",
        "schema_version": 1,
        "workflow": "base_grid",
        "selected_specs": [],
        "seeds": [0],
        "policies": ["greedy", "greedy_fifo"],
        "generation": {
            "mode": "probabilistic",
            "global_quotas": None,
            "per_spec_quotas": None,
        },
        "simulation": {"horizon": 1500, "stay_minutes": None},
        "output": str(tmp_path / output_name),
    }


def test_manifest_cli_dispatches_and_reports_success(tmp_path, monkeypatch):
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs

    manifest = valid_manifest(tmp_path)
    name = next(iter(grid_specs()))
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    invocations = []
    monkeypatch.setattr(experiment_module, "_dispatch", lambda manifest, argv: ())
    monkeypatch.setattr(
        experiment_module,
        "_write_bundle",
        lambda _manifest, _records, invocation: invocations.append(invocation),
    )

    assert experiment_module.main([str(path)]) == 0
    assert invocations == [
        (
            "python",
            "-m",
            "ai_intelligence_lab.fairtriage.benchmark.experiment",
            str(path),
        )
    ]


def test_bundle_publishes_paired_sidecar_files(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)
    pair = SimpleNamespace(spec_name="b1_a2_w0", seed=0)

    def fake_write_sidecar(pair_path, pair_arg):
        pair_path.write_text(
            json.dumps(
                {
                    "schema": "fairtriage.paired-run",
                    "schema_version": 1,
                    "scenario": {
                        "spec_name": pair_arg.spec_name,
                        "spec_hash": "h",
                        "seed": pair_arg.seed,
                    },
                }
            ),
            encoding="utf-8",
        )

    monkeypatch.setattr(
        "ai_intelligence_lab.fairtriage.benchmark.paired_run.write_paired_sidecar",
        fake_write_sidecar,
    )
    experiment_module._write_bundle(
        loaded,
        ((), (pair,)),
        ("python", "-m", "experiment"),
    )

    sidecar = tmp_path / "bundle" / "paired" / "b1_a2_w0-seed-0.jsonl"
    assert sidecar.exists()
    encoded = json.loads(sidecar.read_text(encoding="utf-8"))
    assert encoded["schema"] == "fairtriage.paired-run"


def test_no_paired_directory_when_there_are_no_pairs(tmp_path):
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)
    experiment_module._write_bundle(loaded, ((), ()), ("python", "-m", "experiment"))

    assert not (tmp_path / "bundle" / "paired").exists()


def test_failed_bundle_does_not_publish_completion_marker(tmp_path, monkeypatch):
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)

    def fail_write(records_path, records):
        records_path.write_text("partial", encoding="utf-8")
        raise RuntimeError("execution failed")

    monkeypatch.setattr(experiment_module, "write_records", fail_write)
    with pytest.raises(RuntimeError, match="execution failed"):
        experiment_module._write_bundle(
            loaded, ((), ()), ("python", "-m", "experiment")
        )

    output = tmp_path / "bundle"
    staging = tmp_path / ".bundle.tmp"
    assert not output.exists()
    assert staging.is_dir()
    assert (staging / "experiment.json").is_file()
    assert (staging / "generation.jsonl").is_file()
    assert (staging / "records.jsonl").read_text(encoding="utf-8") == "partial"
    assert not (staging / "status.json").exists()
    assert not (output / "status.json").exists()


def test_status_marker_rename_failure_preserves_uncompleted_bundle(
    tmp_path, monkeypatch
):
    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    loaded = load_experiment_manifest(path)

    original_rename = type(path).rename

    def fail_completion_marker(source, target):
        if source.name == ".status.json.tmp":
            raise OSError("injected completion-marker publication failure")
        return original_rename(source, target)

    monkeypatch.setattr(type(path), "rename", fail_completion_marker)
    with pytest.raises(OSError, match="completion-marker publication failure"):
        experiment_module._write_bundle(
            loaded,
            ((), ()),
            ("python", "-m", "experiment"),
        )

    output = loaded.output
    assert output.is_dir()
    assert (output / "experiment.json").is_file()
    assert (output / "generation.jsonl").is_file()
    assert (output / "records.jsonl").is_file()
    assert not (output / "status.json").exists()
    assert (output / ".status.json.tmp").is_file()


def test_base_manifest_dispatch_executes_exact_policy_subset(tmp_path, monkeypatch):
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    manifest["policies"] = ["greedy_fifo"]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    captured = {}
    from ai_intelligence_lab.fairtriage.benchmark import grid

    def fake_run_grid(
        seeds,
        *,
        stay_minutes=None,
        horizon=1500,
        fixed_quotas=None,
        selected_specs=None,
        selected_policies=None,
    ):
        captured.update(
            {
                "seeds": tuple(seeds),
                "selected_specs": tuple(selected_specs),
                "selected_policies": tuple(selected_policies),
            }
        )
        return ()

    monkeypatch.setattr(grid, "run_grid", fake_run_grid)
    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)
    records, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert records == ()
    assert pairs == ()
    assert captured["selected_specs"] == (name,)
    assert captured["selected_policies"] == ("greedy_fifo",)


def test_specialty_manifest_dispatch_executes_exact_policy_subset(
    tmp_path, monkeypatch
):
    from ai_intelligence_lab.fairtriage.benchmark.grid_specialty import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["workflow"] = "specialty_grid"
    manifest["policies"] = ["optimal", "greedy"]
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    captured = {}
    from ai_intelligence_lab.fairtriage.benchmark import grid_specialty

    def fake_run_grid(
        seeds,
        *,
        stay_minutes=None,
        horizon=1500,
        fixed_quotas=None,
        selected_specs=None,
        selected_policies=None,
    ):
        captured.update(
            {
                "selected_specs": tuple(selected_specs),
                "selected_policies": tuple(selected_policies),
            }
        )
        return ()

    monkeypatch.setattr(grid_specialty, "run_grid", fake_run_grid)
    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)
    _, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    assert captured["selected_specs"] == (name,)
    assert captured["selected_policies"] == ("greedy", "optimal")


def test_repositioning_manifest_dispatch_executes_exact_policy_subset(
    tmp_path, monkeypatch
):
    from ai_intelligence_lab.fairtriage.benchmark.grid_repositioning import grid_specs
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    name = next(iter(grid_specs()))
    manifest = valid_manifest(tmp_path)
    manifest["workflow"] = "repositioning_grid"
    manifest["policies"] = ["greedy_adaptive", "greedy"]
    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")

    captured = {}
    from ai_intelligence_lab.fairtriage.benchmark import grid_repositioning

    def fake_run_grid(
        seeds,
        *,
        stay_minutes=None,
        horizon=1500,
        fixed_quotas=None,
        selected_specs=None,
        selected_policies=None,
    ):
        captured.update(
            {
                "selected_specs": tuple(selected_specs),
                "selected_policies": tuple(selected_policies),
            }
        )
        return ()

    monkeypatch.setattr(grid_repositioning, "run_grid", fake_run_grid)
    from ai_intelligence_lab.fairtriage.benchmark.experiment_manifest import (
        load_experiment_manifest,
    )

    loaded = load_experiment_manifest(path)
    _, pairs = experiment_module._dispatch(loaded, (str(path),))

    assert pairs == ()
    assert captured["selected_specs"] == (name,)
    assert captured["selected_policies"] == ("greedy", "greedy_adaptive")


def test_manifest_cli_rejects_invalid_before_dispatch(tmp_path, monkeypatch):
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps({"schema": "wrong"}), encoding="utf-8")
    called = False

    def dispatch(*args):
        nonlocal called
        called = True
        return ()

    monkeypatch.setattr(experiment_module, "_dispatch", dispatch)
    assert experiment_module.main([str(path)]) == 2
    assert not called


def test_existing_output_destination_rejected_before_dispatch(tmp_path, monkeypatch):
    existing = tmp_path / "existing-output"
    existing.mkdir()
    manifest = valid_manifest(tmp_path, output_name="existing-output")
    from ai_intelligence_lab.fairtriage.benchmark.grid import grid_specs

    name = next(iter(grid_specs()))
    from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash

    manifest["selected_specs"] = [
        {"name": name, "spec_hash": spec_hash(grid_specs()[name])}
    ]
    path = tmp_path / "experiment.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    called = False

    def dispatch(*args):
        nonlocal called
        called = True
        return ()

    monkeypatch.setattr(experiment_module, "_dispatch", dispatch)
    assert experiment_module.main([str(path)]) == 2
    assert not called
