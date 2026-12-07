from ai_intelligence_lab.fairtriage.benchmark import grid_specialty
from ai_intelligence_lab.fairtriage.scenarios.generator import generate_scenario
from ai_intelligence_lab.fairtriage.simulation.engine import simulate


def test_a_full_special_hospital_is_reported_as_full_not_as_missing():
    spec = grid_specialty.grid_specs()["b3_a2_w240"]
    policy = grid_specialty.grid_policies()["greedy"]
    result = simulate(
        generate_scenario(spec, seed=131),
        allocator=policy.allocator,
        repositioning=policy.repositioning,
        priority=policy.priority,
        trace=True,
    )

    step = result.trace[3]
    assert dict(step.free_beds)["H2"] == 0
    assert dict(step.unplaced)["C5"] == "every suitable resource is full"
