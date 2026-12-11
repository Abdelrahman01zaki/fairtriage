import itertools
import random
from collections import Counter
from dataclasses import FrozenInstanceError
from fractions import Fraction

import pytest

from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.allocation.model import AllocationProblem, Demand, Resource
from ai_intelligence_lab.allocation.optimal import optimal_allocate
from ai_intelligence_lab.allocation.validation import validate_allocation
from ai_intelligence_lab.environments.road_network import Junction, Road, RoadNetwork
from ai_intelligence_lab.fairtriage.domain.ambulance import Ambulance
from ai_intelligence_lab.fairtriage.domain.casualty import Casualty
from ai_intelligence_lab.fairtriage.domain.hospital import Hospital
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.simulation.engine import simulate
from ai_intelligence_lab.fairtriage.simulation.scenario import Scenario
from ai_intelligence_lab.fairtriage.transport.fair_wait import (
    FAIR_WAIT_ALLOCATOR_ID,
    FairWaitAllocationContext,
    FairWaitAllocationSpec,
    FairWaitAllocator,
    FairWaitDemandContext,
)


def make_context(problem, categories=None, *, now=3.0):
    if categories is None:
        categories = {demand.id: "RED" for demand in problem.demands}
    return FairWaitAllocationContext.from_problem(
        problem, decision_time=now, synthetic_categories=categories
    )


def test_context_uses_exact_difference_of_the_finite_float_values():
    problem = AllocationProblem(
        (Demand("d", 0, arrived_at=0.1),),
        (Resource("r", 1),),
        {("d", "r"): 1.0},
    )

    (item,) = make_context(problem, now=0.7).demands

    assert item.waiting_age == Fraction.from_float(0.7) - Fraction.from_float(0.1)
    assert item.waiting_age != Fraction.from_float(0.7 - 0.1)


@pytest.mark.parametrize(
    ("arrival", "decision_time", "expected_age"),
    [
        (2**53, 2**53 + 1, 1),
        (2**100, 2**100 + 12_345_678, 12_345_678),
    ],
)
def test_context_preserves_exact_large_integer_timestamps(
    arrival, decision_time, expected_age
):
    problem = AllocationProblem(
        (Demand("d", 0, arrived_at=arrival),),
        (Resource("r", 1),),
        {("d", "r"): 1.0},
    )

    context = make_context(problem, now=decision_time)

    assert context.decision_time == decision_time
    assert context.demands[0].arrived_at == arrival
    assert context.demands[0].waiting_age == Fraction(expected_age)


def test_integer_and_float_timestamps_keep_expected_waits():
    integer_problem = AllocationProblem(
        (Demand("integer", 0, arrived_at=10),),
        (Resource("r", 1),),
        {},
    )

    integer_context = make_context(integer_problem, now=13)

    assert integer_context.demands[0].waiting_age == Fraction(3)


@pytest.mark.parametrize(
    ("arrival", "decision_time"),
    [(10, 13.0), (10.0, 13)],
)
def test_mixed_integer_and_float_timestamps_keep_exact_wait(arrival, decision_time):
    problem = AllocationProblem(
        (Demand("d", 0, arrived_at=arrival),),
        (Resource("r", 1),),
        {},
    )

    context = make_context(problem, now=decision_time)

    assert context.demands[0].waiting_age == Fraction(3)


def test_equal_integer_and_float_timestamps_have_zero_wait():
    for timestamp in (17, 0.7, 2**100):
        problem = AllocationProblem(
            (Demand("d", 0, arrived_at=timestamp),),
            (Resource("r", 1),),
            {},
        )

        context = make_context(problem, now=timestamp)

        assert context.demands[0].waiting_age == Fraction(0)


def test_large_integer_decision_time_before_arrival_is_rejected():
    problem = AllocationProblem(
        (Demand("d", 0, arrived_at=2**53 + 1),),
        (Resource("r", 1),),
        {},
    )

    with pytest.raises(ValueError, match="before arrival"):
        make_context(problem, now=2**53)


@pytest.mark.parametrize("bad_time", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_integer_or_float_context_times_remain_rejected(bad_time):
    problem = AllocationProblem((Demand("d", 0),), (Resource("r", 1),), {})

    with pytest.raises(ValueError, match="decision_time"):
        make_context(problem, now=bad_time)
    with pytest.raises(ValueError, match="arrived_at"):
        FairWaitDemandContext(
            "d", "RED", bad_time, Fraction(0), frozenset(), ()
        )


def test_large_integer_waiting_age_changes_the_fairness_allocation():
    arrival = 2**53
    decision_time = arrival + 1
    problem = AllocationProblem(
        (
            Demand("z-old", 0, arrived_at=arrival),
            Demand("a-new", 0, arrived_at=decision_time),
        ),
        (Resource("only", 1),),
        {("z-old", "only"): 1.0, ("a-new", "only"): 1.0},
    )
    context = make_context(problem, now=decision_time)

    result = FairWaitAllocator().allocate(problem, context)

    assert {item.demand_id: item.waiting_age for item in context.demands} == {
        "z-old": Fraction(1),
        "a-new": Fraction(0),
    }
    assert result.placement_of("z-old") is not None
    assert result.placement_of("a-new") is None


def test_context_rejects_missing_or_extra_category_metadata():
    problem = AllocationProblem((Demand("d", 0),), (Resource("r", 1),), {})

    with pytest.raises(ValueError, match="missing synthetic category metadata"):
        make_context(problem, {})
    with pytest.raises(ValueError, match="unknown demand"):
        make_context(problem, {"d": "RED", "stranger": "GREEN"})


def test_context_validates_decision_time_arrival_and_exact_waiting_age():
    problem = AllocationProblem(
        (Demand("d", 0, arrived_at=2.0),),
        (Resource("r", 1),),
        {("d", "r"): 1.0},
    )

    with pytest.raises(ValueError, match="before arrival"):
        make_context(problem, now=1.0)
    with pytest.raises(ValueError, match="decision_time"):
        make_context(problem, now=float("inf"))

    metadata = make_context(problem, now=3.0).demands[0]
    with pytest.raises(ValueError, match="does not match decision_time"):
        FairWaitAllocationContext(
            3.0,
            (
                FairWaitDemandContext(
                    metadata.demand_id,
                    metadata.synthetic_category,
                    metadata.arrived_at,
                    Fraction(0),
                    metadata.needs,
                    metadata.structurally_feasible_hospital_ids,
                ),
            ),
        )


def test_negative_waiting_age_is_rejected():
    with pytest.raises(ValueError, match="waiting_age"):
        FairWaitDemandContext(
            "d", "RED", 0, Fraction(-1), frozenset(), ()
        )


def test_contexts_are_immutable():
    context = make_context(
        AllocationProblem((Demand("d", 0),), (Resource("r", 1),), {}),
        now=0.0,
    )

    with pytest.raises(FrozenInstanceError):
        context.decision_time = 1.0
    with pytest.raises(FrozenInstanceError):
        context.demands[0].synthetic_category = "GREEN"


def test_structural_feasibility_includes_full_hospitals_but_dynamic_does_not():
    problem = AllocationProblem(
        (Demand("d1", 0), Demand("d2", 0), Demand("d3", 0)),
        (Resource("full", 0), Resource("open", 1)),
        {
            ("d1", "full"): 2.0,
            ("d1", "open"): 3.0,
            ("d2", "full"): 2.0,
            ("d3", "full"): 2.0,
        },
    )

    context = make_context(problem)
    allocator = FairWaitAllocator()
    result = allocator.allocate(problem, context)

    assert context.demands[0].structurally_feasible_hospital_ids == ("full", "open")
    assert context.demands[1].structurally_feasible_hospital_ids == ("full",)
    assert context.demands[1].group_signature == context.demands[2].group_signature
    assert context.demands[0].group_signature != context.demands[1].group_signature
    assert {item.resource_id for item in result.placements} == {"open"}
    assert result.load("full") == 0


def test_groups_use_category_needs_and_structural_feasibility():
    problem = AllocationProblem(
        (
            Demand("same-a", 0, arrived_at=1.0),
            Demand("same-b", 0, arrived_at=2.0),
            Demand("different-needs", 0, arrived_at=2.0, needs=frozenset({"burns"})),
            Demand("different-category", 0, arrived_at=2.0),
        ),
        (Resource("general", 2), Resource("burns", 1, frozenset({"burns"}))),
        {
            (demand_id, resource_id): 1.0
            for demand_id in ("same-a", "same-b", "different-category")
            for resource_id in ("general", "burns")
        }
        | {("different-needs", "burns"): 1.0},
    )
    context = make_context(
        problem,
        {
            "same-a": "RED",
            "same-b": "RED",
            "different-needs": "RED",
            "different-category": "YELLOW",
        },
    )
    by_id = {item.demand_id: item for item in context.demands}

    assert by_id["same-a"].group_signature == by_id["same-b"].group_signature
    assert (
        by_id["same-a"].group_signature
        != by_id["different-needs"].group_signature
    )
    assert (
        by_id["same-a"].group_signature
        != by_id["different-category"].group_signature
    )


def test_singleton_groups_do_not_compete_in_fairness_objective():
    problem = AllocationProblem(
        (
            Demand("short", 0, arrived_at=2.0),
            Demand("long", 0, arrived_at=1.0),
            Demand("singleton", 0, arrived_at=0.0, needs=frozenset({"burns"})),
        ),
        (Resource("only", 1, frozenset({"burns"})),),
        {
            ("short", "only"): 1.0,
            ("long", "only"): 1.0,
            ("singleton", "only"): 1.0,
        },
    )
    context = make_context(problem, now=3.0)

    result = FairWaitAllocator().allocate(problem, context)

    assert result.placement_of("long") is not None
    assert result.placement_of("short") is None
    assert result.placement_of("singleton") is None
    assert {item.demand_id for item in result.unplaced} == {"short", "singleton"}


def test_zero_exposure_group_has_zero_fairness_contribution():
    problem = AllocationProblem(
        (Demand("a", 0), Demand("b", 0)),
        (Resource("r", 1),),
        {("a", "r"): 1.0, ("b", "r"): 1.0},
    )
    context = make_context(problem, now=0.0)

    result = FairWaitAllocator().allocate(problem, context)

    assert len(result.placements) == 1
    assert result.placements[0].demand_id == "a"


def test_allocator_and_spec_expose_stable_identity_without_tunable_parameters():
    spec = FairWaitAllocationSpec()

    assert spec.allocator_id == FAIR_WAIT_ALLOCATOR_ID
    assert spec.parameters == ()
    assert FairWaitAllocator(spec).allocator_id == FAIR_WAIT_ALLOCATOR_ID
    with pytest.raises(ValueError, match="allocator_id"):
        FairWaitAllocationSpec("unknown")


def test_fair_wait_is_deterministic_under_input_permutation():
    problem = AllocationProblem(
        (Demand("b", 0), Demand("a", 0)),
        (Resource("z", 1), Resource("x", 1)),
        {
            ("a", "x"): 1.0,
            ("a", "z"): 1.0,
            ("b", "x"): 1.0,
            ("b", "z"): 1.0,
        },
    )
    reversed_problem = AllocationProblem(
        tuple(reversed(problem.demands)),
        tuple(reversed(problem.resources)),
        problem.cost,
    )

    first = FairWaitAllocator().allocate(problem, make_context(problem))
    second = FairWaitAllocator().allocate(
        reversed_problem, make_context(reversed_problem)
    )

    assert first == second
    assert first.placement_of("a").resource_id == "x"
    assert first.placement_of("b").resource_id == "z"


@pytest.mark.parametrize(
    "resource_order",
    [("a_high", "z_low"), ("z_low", "a_high")],
)
def test_large_integer_travel_costs_remain_exact_in_either_resource_order(
    resource_order,
):
    high = 2**53 + 1
    low = 2**53
    problem = AllocationProblem(
        (Demand("d", 0),),
        tuple(Resource(resource_id, 1) for resource_id in resource_order),
        {("d", "a_high"): high, ("d", "z_low"): low},
    )
    context = make_context(problem, now=0.0)

    result = FairWaitAllocator().allocate(problem, context)

    placement = result.placement_of("d")
    assert placement.resource_id == "z_low"
    assert placement.cost == low
    assert isinstance(placement.cost, int)


@pytest.mark.parametrize(
    ("high_cost", "low_cost"),
    [(8, 7), (3.5, 2.25)],
)
@pytest.mark.parametrize(
    "resource_order",
    [("a_high", "z_low"), ("z_low", "a_high")],
)
def test_integer_and_float_travel_costs_keep_their_order(
    high_cost, low_cost, resource_order
):
    problem = AllocationProblem(
        (Demand("d", 0),),
        tuple(Resource(resource_id, 1) for resource_id in resource_order),
        {("d", "a_high"): high_cost, ("d", "z_low"): low_cost},
    )
    context = make_context(problem, now=0.0)

    result = FairWaitAllocator().allocate(problem, context)

    assert result.placement_of("d").resource_id == "z_low"


@pytest.mark.parametrize("resource_order", [("a", "z"), ("z", "a")])
def test_equal_travel_costs_use_deterministic_id_tie_break(resource_order):
    problem = AllocationProblem(
        (Demand("d", 0),),
        tuple(Resource(resource_id, 1) for resource_id in resource_order),
        {("d", "a"): 4.5, ("d", "z"): 4.5},
    )
    context = make_context(problem, now=0.0)

    result = FairWaitAllocator().allocate(problem, context)

    assert result.placement_of("d").resource_id == "a"


def test_allocator_rejects_context_that_does_not_match_problem():
    problem = AllocationProblem(
        (Demand("d", 0),), (Resource("r", 1),), {("d", "r"): 1.0}
    )
    wrong_problem = AllocationProblem(
        (Demand("d", 0, needs=frozenset({"burns"})),),
        (Resource("r", 1, frozenset({"burns"})),),
        {("d", "r"): 1.0},
    )

    with pytest.raises(ValueError, match="needs do not match"):
        FairWaitAllocator().allocate(problem, make_context(wrong_problem))


def test_simulation_builds_context_at_the_explicit_decision_time():
    network = RoadNetwork(
        (Junction("scene", 0.0, 0.0), Junction("hospital", 1.0, 0.0)),
        (Road("scene", "hospital", 1.0),),
    )
    scenario = Scenario(
        network,
        Incident("incident", "scene", (Casualty("c", TriageCategory.RED, 0.5),)),
        (Hospital("h", "hospital", 1),),
        (Ambulance("a", "scene"),),
    )
    seen = []

    class RecordingAllocator(FairWaitAllocator):
        def allocate(self, problem, context):
            seen.append((context.decision_time, context.demands[0].synthetic_category))
            return super().allocate(problem, context)

    result = simulate(scenario, allocator=RecordingAllocator())

    assert result.transport_of("c") is not None
    assert seen == [(0.5, "RED")]


def _brute_score(problem, context, chosen):
    priorities = sorted({item.priority for item in problem.demands})
    service = tuple(
        -sum(
            item.priority == priority and item.id in chosen
            for item in problem.demands
        )
        for priority in priorities
    )
    metadata = {item.demand_id: item for item in context.demands}
    groups = {}
    for item in context.demands:
        groups.setdefault(item.group_signature, []).append(item)
    unmet = Fraction(0)
    for members in groups.values():
        if len(members) < 2:
            continue
        total = sum((item.waiting_age for item in members), start=Fraction(0))
        if total:
            served = sum(
                (item.waiting_age for item in members if item.demand_id in chosen),
                start=Fraction(0),
            )
            unmet += (total - served) / total
    travel = sum(
        (
            Fraction.from_float(float(problem.cost_of(demand_id, resource_id)))
            for demand_id, resource_id in chosen.items()
        ),
        start=Fraction(0),
    )
    eligible_pairs = sorted(
        (demand.id, resource.id)
        for demand in problem.demands
        for resource in problem.resources
        if resource.capacity > 0
        and resource.can_serve(demand)
        and problem.cost_of(demand.id, resource.id) is not None
    )
    pair_index = {pair: index for index, pair in enumerate(eligible_pairs)}
    tie = sum(
        -(1 << (len(eligible_pairs) - pair_index[(demand_id, resource_id)] - 1))
        for demand_id, resource_id in chosen.items()
    )
    assert set(chosen) <= metadata.keys()
    return service, unmet, travel, tie


def _brute_best_score(problem, context):
    choices = [
        [
            None,
            *(
                resource.id
                for resource in problem.resources
                if resource.capacity > 0
                and resource.can_serve(demand)
                and problem.cost_of(demand.id, resource.id) is not None
            ),
        ]
        for demand in problem.demands
    ]
    best = None
    for combination in itertools.product(*choices):
        chosen = {
            demand.id: resource_id
            for demand, resource_id in zip(problem.demands, combination, strict=True)
            if resource_id is not None
        }
        loads = Counter(chosen.values())
        if any(
            loads[resource.id] > resource.capacity for resource in problem.resources
        ):
            continue
        score = _brute_score(problem, context, chosen)
        if best is None or score < best:
            best = score
    return best


def test_small_instances_match_brute_force_lexicographic_optimum():
    for seed in range(60):
        rng = random.Random(seed)
        demands = tuple(
            Demand(
                f"d{index}",
                rng.randrange(3),
                arrived_at=float(rng.randrange(4)),
                needs=frozenset(rng.choice(((), ("burns",)))),
            )
            for index in range(rng.randrange(1, 5))
        )
        resources = tuple(
            Resource(
                f"r{index}",
                rng.randrange(3),
                frozenset(rng.choice(((), ("burns",)))),
            )
            for index in range(rng.randrange(1, 4))
        )
        costs = {
            (demand.id, resource.id): rng.choice((0.1, 1.0, 2.0))
            for demand in demands
            for resource in resources
            if rng.random() < 0.75
        }
        problem = AllocationProblem(demands, resources, costs)
        categories = {
            item.id: rng.choice(("RED", "YELLOW", "GREEN")) for item in demands
        }
        context = make_context(problem, categories, now=4.0)

        result = FairWaitAllocator().allocate(problem, context)

        validate_allocation(problem, result)
        chosen = {
            item.demand_id: item.resource_id for item in result.placements
        }
        assert _brute_score(problem, context, chosen) == _brute_best_score(
            problem, context
        ), f"seed {seed}"


def test_greedy_and_legacy_optimal_entry_points_keep_their_existing_behavior():
    problem = AllocationProblem(
        (Demand("red", 0), Demand("green", 1)),
        (Resource("near", 1), Resource("far", 1)),
        {
            ("red", "near"): 1.0,
            ("red", "far"): 2.0,
            ("green", "near"): 1.0,
            ("green", "far"): 2.0,
        },
    )

    assert greedy_allocate(problem).placement_of("red").resource_id == "near"
    assert optimal_allocate(problem).placement_of("red").resource_id == "near"
