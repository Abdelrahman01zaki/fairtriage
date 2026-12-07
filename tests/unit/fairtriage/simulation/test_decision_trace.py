from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.allocation.optimal import optimal_allocate
from ai_intelligence_lab.fairtriage.scenarios.generator import (
    ScenarioSpec,
    generate_scenario,
)
from ai_intelligence_lab.fairtriage.simulation.engine import simulate

SPEC = ScenarioSpec(special_hospitals=1, special_need_share=0.25)
SEEDS = (3, 5, 131)


def test_trace_is_off_by_default():
    assert simulate(generate_scenario(SPEC, seed=3)).trace == ()


def test_tracing_changes_nothing_else():
    for seed in SEEDS:
        scenario = generate_scenario(SPEC, seed=seed)
        for allocator in (greedy_allocate, optimal_allocate):
            plain = simulate(scenario, allocator=allocator)
            traced = simulate(scenario, allocator=allocator, trace=True)

            assert traced.transports == plain.transports
            assert traced.unserved == plain.unserved
            assert traced.end_time == plain.end_time
            assert traced.final_state.ambulances == plain.final_state.ambulances
            assert dict(traced.final_state.occupied) == dict(plain.final_state.occupied)


def test_one_step_per_transport_in_the_same_order():
    for seed in SEEDS:
        result = simulate(generate_scenario(SPEC, seed=seed), trace=True)

        assert len(result.trace) == len(result.transports)
        for step, transport in zip(result.trace, result.transports, strict=True):
            assert step.casualty_id == transport.casualty_id
            assert step.ambulance_id == transport.ambulance_id
            assert step.hospital_id == transport.hospital_id
            assert step.time == transport.dispatched_at


def test_each_step_sends_a_waiting_casualty_to_a_hospital_with_a_free_bed():
    scenario = generate_scenario(SPEC, seed=131)
    result = simulate(scenario, allocator=optimal_allocate, trace=True)

    for step in result.trace:
        assert step.casualty_id in step.waiting
        assert dict(step.free_beds)[step.hospital_id] >= 1
        assert (step.casualty_id, step.hospital_id) in step.planned


def test_the_same_seed_gives_the_same_trace():
    first = simulate(generate_scenario(SPEC, seed=5), trace=True)
    second = simulate(generate_scenario(SPEC, seed=5), trace=True)

    assert first.trace == second.trace
