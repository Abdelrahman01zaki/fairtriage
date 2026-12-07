import pytest

from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
from ai_intelligence_lab.fairtriage.scenarios.generator import generate_scenario
from ai_intelligence_lab.fairtriage.simulation.engine import simulate

SPEC = grid_specialty.grid_specs()["b3_a2_w240"]


def test_a_very_long_stay_only_delays_those_who_found_no_bed():
    scenario = generate_scenario(SPEC, seed=131)

    plain = simulate(scenario)
    long_stay = simulate(scenario, stay_minutes=1e9)

    sent = len(plain.transports)
    late = long_stay.transports[sent:]
    assert long_stay.transports[:sent] == plain.transports
    assert {t.casualty_id for t in late} == set(plain.unserved)
    assert all(t.dispatched_at >= 1e9 for t in late)
    assert long_stay.unserved == ()


def test_freed_beds_serve_everyone_and_end_empty():
    result = simulate(generate_scenario(SPEC, seed=131), stay_minutes=30.0)

    assert result.unserved == ()
    assert set(result.final_state.occupied.values()) == {0}


@pytest.mark.parametrize("bad", [0, -1.0, float("nan"), float("inf")])
def test_a_stay_must_be_positive_and_finite(bad):
    with pytest.raises(ValueError):
        simulate(generate_scenario(SPEC, seed=131), stay_minutes=bad)
