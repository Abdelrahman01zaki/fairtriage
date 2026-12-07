import hashlib
import json

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid, grid_specialty
from ai_intelligence_lab.fairtriage.scenarios.generator import generate_scenario
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.workbench import api
from ai_intelligence_lab.workbench.api import route
from ai_intelligence_lab.workbench.serialize import result_to_dict

SIMULATE = "/api/simulate?grid=specialty&cell=b3_a2_w240&seed=131&policy=optimal"

BAD_REQUESTS = [
    "/api/scenario",
    "/api/scenario?grid=nope&cell=b1_a2_w0&seed=1",
    "/api/scenario?grid=plain&cell=nope&seed=1",
    "/api/scenario?grid=plain&cell=b1_a2_w0&seed=-1",
    "/api/scenario?grid=plain&cell=b1_a2_w0&seed=1.5",
    "/api/scenario?grid=plain&cell=b1_a2_w0&seed=1000000",
    "/api/scenario?grid=plain&cell=b1_a2_w0&seed=",
    "/api/scenario?grid=plain&cell=b1_a2_w0&seed=1&seed=2",
    "/api/simulate?grid=plain&cell=b1_a2_w0&seed=1",
    "/api/simulate?grid=plain&cell=b1_a2_w0&seed=1&policy=optimal",
    "/api/simulate?grid=plain&cell=../../etc&seed=1&policy=greedy",
]


def test_scenario_is_served_for_a_named_cell():
    status, body = route("/api/scenario?grid=plain&cell=b2_a3_w60&seed=7")

    assert status == 200
    assert body["seed"] == 7
    assert len(body["scenario"]["casualties"]) == grid.CASUALTIES
    assert len(body["scenario"]["hospitals"]) == grid.HOSPITALS


def test_the_cell_decides_the_beds():
    _, body = route("/api/scenario?grid=plain&cell=b3_a2_w0&seed=7")

    assert {h["beds"] for h in body["scenario"]["hospitals"]} == {3}


@pytest.mark.parametrize("target", BAD_REQUESTS)
def test_a_bad_request_is_refused(target):
    status, body = route(target)

    assert status == 400
    assert "error" in body


@pytest.mark.parametrize("target", ["/", "/api/nothing"])
def test_unknown_paths_are_not_found(target):
    status, body = route(target)

    assert status == 404
    assert "error" in body


def test_simulate_is_repeatable_and_names_its_digest():
    first = route(SIMULATE)
    second = route(SIMULATE)

    assert first == second
    status, body = first
    assert status == 200
    canonical = json.dumps(body["result"], sort_keys=True, separators=(",", ":"))
    assert body["sha256"] == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert json.loads(json.dumps(body)) == body


def test_simulate_accounts_for_every_casualty():
    _, body = route(SIMULATE)

    result = body["result"]
    assert len(result["transports"]) + len(result["unserved"]) == grid.CASUALTIES


def test_simulate_adds_nothing_to_the_engine():
    spec = grid_specialty.grid_specs()["b3_a2_w240"]
    policy = grid_specialty.grid_policies()["optimal"]
    direct = simulate(
        generate_scenario(spec, seed=131),
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
    )

    _, body = route(SIMULATE)

    assert body["result"] == result_to_dict(direct)


def test_grid_serves_the_saved_summary():
    status, body = route("/api/grid")

    assert status == 200
    assert body == json.loads(api.SUMMARY_PATH.read_text(encoding="utf-8"))


def test_grid_reports_a_missing_file(monkeypatch, tmp_path):
    monkeypatch.setattr(api, "SUMMARY_PATH", tmp_path / "missing.json")

    status, body = route("/api/grid")

    assert status == 503
    assert "error" in body
