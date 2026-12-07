import json

from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.workbench.serialize import result_to_dict, scenario_to_dict

SPEC = ScenarioSpec(special_hospitals=1, special_need_share=0.25)


def _run(seed):
    scenario = generate_scenario(SPEC, seed=seed)
    return scenario, simulate(scenario)


def test_scenario_dict_is_plain_json_and_complete():
    scenario, _ = _run(3)

    data = scenario_to_dict(scenario)

    assert json.loads(json.dumps(data)) == data
    assert len(data["casualties"]) == SPEC.casualties
    assert len(data["hospitals"]) == SPEC.hospitals
    assert len(data["ambulances"]) == SPEC.ambulances
    assert len(data["junctions"]) == SPEC.junctions


def test_result_dict_accounts_for_every_casualty():
    _, result = _run(3)

    data = result_to_dict(result)

    assert json.loads(json.dumps(data)) == data
    assert len(data["transports"]) + len(data["unserved"]) == SPEC.casualties


def test_the_same_seed_gives_identical_dicts():
    first, first_result = _run(5)
    second, second_result = _run(5)

    assert scenario_to_dict(first) == scenario_to_dict(second)
    assert result_to_dict(first_result) == result_to_dict(second_result)


def test_categories_and_needs_are_plain_strings():
    scenario, _ = _run(3)

    data = scenario_to_dict(scenario)

    categories = {c["category"] for c in data["casualties"]}
    assert categories <= {"RED", "YELLOW", "GREEN", "BLACK"}
    assert all(isinstance(n, str) for c in data["casualties"] for n in c["needs"])
