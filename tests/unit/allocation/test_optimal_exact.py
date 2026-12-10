from ai_intelligence_lab.allocation.model import (
    AllocationProblem,
    Demand,
    Resource,
)
from ai_intelligence_lab.allocation.optimal import optimal_allocate


def test_a_difference_too_small_for_float_sums_still_decides():
    big = float(2**60)
    problem = AllocationProblem(
        (Demand("d1", 0, 0.0), Demand("d2", 0, 0.0)),
        (Resource("r1", 1), Resource("r2", 1)),
        {
            ("d1", "r1"): big,
            ("d2", "r2"): 1.0,
            ("d1", "r2"): big,
            ("d2", "r1"): 0.5,
        },
    )
    assert big + 1.0 == big + 0.5

    allocation = optimal_allocate(problem)

    assert allocation.placement_of("d1").resource_id == "r2"
    assert allocation.placement_of("d2").resource_id == "r1"
