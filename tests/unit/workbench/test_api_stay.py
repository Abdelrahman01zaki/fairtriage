from dataclasses import replace

import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
from ai_intelligence_lab.fairtriage.benchmark.records import spec_hash
from ai_intelligence_lab.fairtriage.scenarios.generator import generate_scenario
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.workbench import api
from ai_intelligence_lab.workbench.api import route
from ai_intelligence_lab.workbench.serialize import result_to_dict

CELL = "b3_a2_w240"
SCENARIO = f"/api/scenario?grid=specialty&cell={CELL}&seed=131"
SIMULATE = f"/api/simulate?grid=specialty&cell={CELL}&seed=131&policy=optimal"
TRACE = f"/api/trace?grid=specialty&cell={CELL}&seed=131&policy=optimal"
CASUALTIES = 12
BAD_STAYS = ["", "0", "-5", "45", "30.0", "abc", "nan", "30&stay_minutes=60"]


def served(body):
    return len(body["result"]["transports"])


def test_without_a_stay_three_casualties_are_never_served():
    status, body = route(SIMULATE)

    assert status == 200
    assert body["stay_minutes"] is None
    assert served(body) == 9
    assert set(body["result"]["unserved"]) == {"C1", "C6", "C8"}


@pytest.mark.parametrize("stay", ["30", "60", "120", "240"])
def test_every_listed_stay_is_accepted_and_every_casualty_is_counted(stay):
    status, body = route(f"{SIMULATE}&stay_minutes={stay}")

    assert status == 200
    assert body["stay_minutes"] == float(stay)
    assert served(body) + len(body["result"]["unserved"]) == CASUALTIES


# ADR 0008 measured stays of 30, 120 and 240 on this seed; 60 was not measured.
@pytest.mark.parametrize("stay", ["30", "120", "240"])
def test_with_a_measured_stay_everyone_is_served(stay):
    _, body = route(f"{SIMULATE}&stay_minutes={stay}")

    assert body["result"]["unserved"] == []
    assert served(body) == CASUALTIES


def test_the_stay_enters_the_spec_hash_only_when_it_is_set():
    spec = grid_specialty.grid_specs()[CELL]

    _, plain = route(SIMULATE)
    _, with_stay = route(f"{SIMULATE}&stay_minutes=120")

    assert plain["spec_hash"] == spec_hash(spec)
    assert with_stay["spec_hash"] == spec_hash(replace(spec, stay_minutes=120.0))
    assert with_stay["spec_hash"] != plain["spec_hash"]


def test_a_reply_with_a_stay_equals_a_direct_run():
    spec = replace(grid_specialty.grid_specs()[CELL], stay_minutes=120.0)
    policy = grid_specialty.grid_policies()["optimal"]
    direct = simulate(
        generate_scenario(spec, seed=131),
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        stay_minutes=spec.stay_minutes,
    )

    _, body = route(f"{SIMULATE}&stay_minutes=120")

    assert body["result"] == result_to_dict(direct)


def test_the_trace_follows_the_same_stay():
    _, run = route(f"{SIMULATE}&stay_minutes=120")

    status, trace = route(f"{TRACE}&stay_minutes=120")

    assert status == 200
    assert trace["stay_minutes"] == 120.0
    sent = [t["casualty_id"] for t in run["result"]["transports"]]
    assert [s["casualty_id"] for s in trace["steps"]] == sent


def test_the_scenario_itself_does_not_depend_on_the_stay():
    _, plain = route(SCENARIO)

    status, with_stay = route(f"{SCENARIO}&stay_minutes=60")

    assert status == 200
    assert with_stay["stay_minutes"] == 60.0
    assert with_stay["scenario"] == plain["scenario"]


@pytest.mark.parametrize("stay", BAD_STAYS)
def test_a_stay_outside_the_list_is_refused(stay):
    status, body = route(f"{SIMULATE}&stay_minutes={stay}")

    assert status == 400
    assert "error" in body


def test_an_unexpected_error_is_answered_with_500_and_no_detail(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(api, "simulate", boom)

    status, body = route(SIMULATE)

    assert status == 500
    assert "RuntimeError" in body["error"]
    assert "secret detail" not in body["error"]


def test_a_broken_summary_file_is_answered_with_500(monkeypatch, tmp_path):
    broken = tmp_path / "summary.json"
    broken.write_text("not json", encoding="utf-8")
    monkeypatch.setattr(api, "SUMMARY_PATH", broken)

    status, body = route("/api/grid")

    assert status == 500
    assert "error" in body
