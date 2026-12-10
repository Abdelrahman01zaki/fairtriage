from ai_intelligence_lab.fairtriage.dispatch.routing import find_route
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation import engine
from ai_intelligence_lab.fairtriage.transport import problem

SPEC = ScenarioSpec(
    casualties=30, hospitals=4, beds_per_hospital=5, ambulances=4, junctions=20
)


def run_counting(monkeypatch, *, cached):
    scenario = generate_scenario(SPEC, seed=3)
    calls = []

    def counting(network, source, target):
        calls.append(target)
        return find_route(network, source, target)

    monkeypatch.setattr(problem, "find_route", counting)
    if not cached:
        original = engine.build_transport_problem

        def without_cache(*args, minutes_to, **kwargs):
            return original(*args, **kwargs)

        monkeypatch.setattr(engine, "build_transport_problem", without_cache)
        monkeypatch.setattr(engine, "hospital_minutes", lambda *args: {})
    result = engine.simulate(scenario, trace=True)
    monkeypatch.undo()
    return result, len(calls)


def test_the_cache_changes_nothing_in_the_result(monkeypatch):
    cached, _ = run_counting(monkeypatch, cached=True)
    searched, _ = run_counting(monkeypatch, cached=False)

    assert cached == searched
    assert cached.trace


def test_each_hospital_route_is_searched_once_per_run(monkeypatch):
    _, with_cache = run_counting(monkeypatch, cached=True)
    _, without = run_counting(monkeypatch, cached=False)

    assert with_cache == SPEC.hospitals
    assert without > SPEC.hospitals
