"""Fairness-aware allocation over domain-free transport problems.

The simulation supplies the domain facts that an AllocationProblem does not
carry (the synthetic category and the explicit decision time). This module
keeps those facts in immutable context objects, then optimizes the established
tier-service order, normalized unmet waiting exposure, travel cost, and an ID
based deterministic tie-break in that order.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction

from ai_intelligence_lab.allocation.greedy import _why_not
from ai_intelligence_lab.allocation.model import (
    Allocation,
    AllocationProblem,
    Placement,
    Unplaced,
)
from ai_intelligence_lab.core.numeric import is_finite_number

FAIR_WAIT_ALLOCATOR_ID = "fair_wait_normalized_unmet_exposure_v1"


def _finite_non_negative_time(value: object, name: str) -> int | float:
    message = f"{name} must be a finite time of zero or more minutes"
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not is_finite_number(value)
    ):
        raise ValueError(message)
    converted = int(value) if isinstance(value, int) else float(value)
    if converted < 0:
        raise ValueError(message)
    return converted


def _waiting_age(now: int | float, arrived_at: int | float) -> Fraction:
    """Subtract exact integer or represented float values without rounding."""
    return Fraction(now) - Fraction(arrived_at)


@dataclass(frozen=True, slots=True)
class FairWaitDemandContext:
    """Fairness metadata for one demand, including its structural eligibility."""

    demand_id: str
    synthetic_category: str
    arrived_at: int | float
    waiting_age: Fraction
    needs: frozenset[str]
    structurally_feasible_hospital_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.demand_id, str) or not self.demand_id:
            raise ValueError("a fair-wait demand context needs a demand id")
        if not isinstance(self.synthetic_category, str) or not self.synthetic_category:
            raise ValueError(
                f"demand {self.demand_id!r}: synthetic category metadata is required"
            )
        arrived_at = _finite_non_negative_time(
            self.arrived_at, f"demand {self.demand_id!r}: arrived_at"
        )
        if not isinstance(self.waiting_age, Fraction) or self.waiting_age < 0:
            raise ValueError(
                f"demand {self.demand_id!r}: waiting_age must be a non-negative "
                "Fraction"
            )
        if isinstance(self.needs, str):
            raise ValueError(f"demand {self.demand_id!r}: needs must be a collection")
        try:
            needs = frozenset(self.needs)
        except TypeError:
            raise ValueError(
                f"demand {self.demand_id!r}: needs must be a collection of strings"
            ) from None
        if not all(isinstance(item, str) for item in needs):
            raise ValueError(f"demand {self.demand_id!r}: needs must contain strings")
        if isinstance(self.structurally_feasible_hospital_ids, str):
            raise ValueError(
                f"demand {self.demand_id!r}: feasible hospital ids must be a collection"
            )
        feasible = tuple(self.structurally_feasible_hospital_ids)
        if not all(isinstance(item, str) and item for item in feasible):
            raise ValueError(
                f"demand {self.demand_id!r}: feasible hospital ids must be "
                "non-empty strings"
            )
        feasible = tuple(sorted(feasible))
        if len(set(feasible)) != len(feasible):
            raise ValueError(
                f"demand {self.demand_id!r}: duplicate structurally feasible "
                "hospital id"
            )
        object.__setattr__(self, "arrived_at", arrived_at)
        object.__setattr__(self, "needs", needs)
        object.__setattr__(self, "structurally_feasible_hospital_ids", feasible)

    @property
    def group_signature(self) -> tuple[str, frozenset[str], tuple[str, ...]]:
        """The approved structural group key, independent of free-bed counts."""
        return (
            self.synthetic_category,
            self.needs,
            self.structurally_feasible_hospital_ids,
        )


@dataclass(frozen=True, slots=True)
class FairWaitAllocationContext:
    """The decision-time snapshot needed by the fairness-aware allocator."""

    decision_time: int | float
    demands: tuple[FairWaitDemandContext, ...]

    def __post_init__(self) -> None:
        now = _finite_non_negative_time(self.decision_time, "decision_time")
        demands = tuple(self.demands)
        if not demands:
            raise ValueError("a fair-wait allocation context needs at least one demand")
        if not all(isinstance(item, FairWaitDemandContext) for item in demands):
            raise ValueError("demands must contain FairWaitDemandContext instances")
        ids = [item.demand_id for item in demands]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate demand id in fair-wait context")
        for item in demands:
            if item.arrived_at > now:
                raise ValueError(
                    f"demand {item.demand_id!r}: decision_time is before arrival"
                )
            expected = _waiting_age(now, item.arrived_at)
            if item.waiting_age != expected:
                raise ValueError(
                    f"demand {item.demand_id!r}: waiting_age does not match "
                    "decision_time"
                )
        object.__setattr__(self, "decision_time", now)
        object.__setattr__(self, "demands", demands)

    @classmethod
    def from_problem(
        cls,
        problem: AllocationProblem,
        *,
        decision_time: int | float,
        synthetic_categories: Mapping[str, str],
    ) -> FairWaitAllocationContext:
        """Build metadata at an explicit time; reachability ignores capacity.

        ``synthetic_categories`` must contain the actual synthetic category for
        every demand. Missing metadata is an error rather than an invented tier.
        Structural feasibility is specialty compatibility plus a non-missing
        route cost, even when the resource currently has zero free capacity.
        """
        now = _finite_non_negative_time(decision_time, "decision_time")
        demand_ids = {demand.id for demand in problem.demands}
        missing = demand_ids - synthetic_categories.keys()
        if missing:
            demand_id = min(missing)
            raise ValueError(
                f"missing synthetic category metadata for demand {demand_id!r}"
            )
        extra = synthetic_categories.keys() - demand_ids
        if extra:
            demand_id = min(extra)
            raise ValueError(
                f"synthetic category metadata given for unknown demand {demand_id!r}"
            )

        contexts: list[FairWaitDemandContext] = []
        for demand in problem.demands:
            arrived_at = _finite_non_negative_time(
                demand.arrived_at, f"demand {demand.id!r}: arrived_at"
            )
            if arrived_at > now:
                raise ValueError(
                    f"demand {demand.id!r}: decision_time is before arrival"
                )
            feasible = tuple(
                resource.id
                for resource in problem.resources
                if resource.can_serve(demand)
                and problem.cost_of(demand.id, resource.id) is not None
            )
            category = synthetic_categories[demand.id]
            contexts.append(
                FairWaitDemandContext(
                    demand.id,
                    category,
                    arrived_at,
                    _waiting_age(now, arrived_at),
                    demand.needs,
                    feasible,
                )
            )
        return cls(now, tuple(contexts))


@dataclass(frozen=True, slots=True)
class FairWaitAllocationSpec:
    """The fixed Phase 3A objective and its stable benchmark identity."""

    allocator_id: str = FAIR_WAIT_ALLOCATOR_ID

    def __post_init__(self) -> None:
        if self.allocator_id != FAIR_WAIT_ALLOCATOR_ID:
            raise ValueError(f"allocator_id must be {FAIR_WAIT_ALLOCATOR_ID!r}")

    @property
    def parameters(self) -> tuple[tuple[str, object], ...]:
        """There are no tunable Phase 3A parameters; policy choices stay fixed."""
        return ()


class FairWaitAllocator:
    """Optimize one transport problem using its matching decision context."""

    def __init__(self, spec: FairWaitAllocationSpec | None = None) -> None:
        if spec is not None and not isinstance(spec, FairWaitAllocationSpec):
            raise ValueError("spec must be a FairWaitAllocationSpec")
        self.spec = FairWaitAllocationSpec() if spec is None else spec

    @property
    def allocator_id(self) -> str:
        return self.spec.allocator_id

    def allocate(
        self,
        problem: AllocationProblem,
        context: FairWaitAllocationContext,
    ) -> Allocation:
        """Return the exact optimum under the documented lexicographic order."""
        context_by_id = {item.demand_id: item for item in context.demands}
        demands_by_id = {item.id: item for item in problem.demands}
        if context_by_id.keys() != demands_by_id.keys():
            raise ValueError("fair-wait context demand ids do not match the problem")
        for demand_id, metadata in context_by_id.items():
            demand = demands_by_id[demand_id]
            if metadata.arrived_at != demand.arrived_at:
                raise ValueError(
                    "fair-wait context arrival time does not match "
                    f"demand {demand_id!r}"
                )
            if metadata.needs != demand.needs:
                raise ValueError(
                    f"fair-wait context needs do not match demand {demand_id!r}"
                )
            feasible = tuple(
                sorted(
                    resource.id
                    for resource in problem.resources
                    if resource.can_serve(demand)
                    and problem.cost_of(demand_id, resource.id) is not None
                )
            )
            if metadata.structurally_feasible_hospital_ids != feasible:
                raise ValueError(
                    "fair-wait context structural feasibility does not match "
                    f"demand {demand_id!r}"
                )

        pairs = [
            (demand.id, resource.id, cost)
            for demand in problem.demands
            for resource in problem.resources
            if resource.capacity > 0
            and resource.can_serve(demand)
            and (cost := problem.cost_of(demand.id, resource.id)) is not None
        ]
        pairs.sort(key=lambda pair: (pair[0], pair[1]))
        if not pairs:
            return _allocation_without_placements(problem)

        fair_weights = _normalized_exposure_weights(context)
        fairness_one = math.lcm(
            *(weight.denominator for weight in fair_weights.values())
        )
        fair_whole = {
            demand_id: weight.numerator * (fairness_one // weight.denominator)
            for demand_id, weight in fair_weights.items()
        }

        travel_fractions = [Fraction(cost) for _, _, cost in pairs]
        travel_one = math.lcm(
            *(value.denominator for value in travel_fractions)
        )
        travel_whole = [
            value.numerator * (travel_one // value.denominator)
            for value in travel_fractions
        ]

        pair_count = len(pairs)
        id_cost = [-(1 << (pair_count - index - 1)) for index in range(pair_count)]
        id_bound = (1 << pair_count) - 1
        travel_bound = sum(
            max(
                (
                    whole
                    for (demand_id, _, _), whole in zip(
                        pairs, travel_whole, strict=True
                    )
                    if demand_id == demand.id
                ),
                default=0,
            )
            for demand in problem.demands
        )
        travel_scale = id_bound + 1
        lower_objective_bound = travel_bound * travel_scale + id_bound + 1
        fairness_scale = lower_objective_bound
        max_fairness = sum(fair_whole.values())
        tier_scale = max_fairness * fairness_scale + lower_objective_bound

        priorities = sorted({demand.priority for demand in problem.demands})
        base = len(problem.demands) + 1
        priority_place = {
            priority: base ** (len(priorities) - index - 1)
            for index, priority in enumerate(priorities)
        }

        source = 0
        first_demand = 1
        first_resource = first_demand + len(problem.demands)
        sink = first_resource + len(problem.resources)
        network = _ResidualNetwork(sink + 1)
        demand_index = {item.id: index for index, item in enumerate(problem.demands)}
        resource_index = {
            item.id: index for index, item in enumerate(problem.resources)
        }
        for index in range(len(problem.demands)):
            network.add(source, first_demand + index, 1, 0)

        assignment_edges: list[tuple[str, str, float, int]] = []
        for (demand_id, resource_id, cost), travel, tie in zip(
            pairs, travel_whole, id_cost, strict=True
        ):
            demand = demands_by_id[demand_id]
            reward = (
                priority_place[demand.priority] * tier_scale
                + fair_whole[demand_id] * fairness_scale
            )
            edge_cost = -reward + travel * travel_scale + tie
            edge = network.add(
                first_demand + demand_index[demand_id],
                first_resource + resource_index[resource_id],
                1,
                edge_cost,
            )
            assignment_edges.append((demand_id, resource_id, cost, edge))
        for index, resource in enumerate(problem.resources):
            network.add(first_resource + index, sink, resource.capacity, 0)

        network.push_while_negative(source, sink)
        placed = {
            demand_id: Placement(demand_id, resource_id, cost)
            for demand_id, resource_id, cost, edge in assignment_edges
            if network.is_used(edge)
        }
        order = sorted(
            problem.demands,
            key=lambda demand: (
                demand.priority,
                demand.arrived_at,
                demand.id,
            ),
        )
        return Allocation(
            tuple(placed[demand.id] for demand in order if demand.id in placed),
            tuple(
                Unplaced(demand.id, _why_not(problem, demand))
                for demand in order
                if demand.id not in placed
            ),
        )


def _normalized_exposure_weights(
    context: FairWaitAllocationContext,
) -> dict[str, Fraction]:
    groups: dict[
        tuple[str, frozenset[str], tuple[str, ...]], list[FairWaitDemandContext]
    ] = {}
    for demand in context.demands:
        groups.setdefault(demand.group_signature, []).append(demand)

    weights = {item.demand_id: Fraction(0) for item in context.demands}
    for members in groups.values():
        if len(members) < 2:
            continue
        total_exposure = sum(
            (item.waiting_age for item in members), start=Fraction(0)
        )
        if total_exposure == 0:
            continue
        for item in members:
            weights[item.demand_id] = item.waiting_age / total_exposure
    return weights


def _allocation_without_placements(problem: AllocationProblem) -> Allocation:
    order = sorted(
        problem.demands,
        key=lambda demand: (demand.priority, demand.arrived_at, demand.id),
    )
    return Allocation(
        (),
        tuple(Unplaced(demand.id, _why_not(problem, demand)) for demand in order),
    )


class _ResidualNetwork:
    """Integer min-cost flow network; reverse edges are stored as ``edge ^ 1``."""

    def __init__(self, size: int) -> None:
        self._size = size
        self._out: list[list[int]] = [[] for _ in range(size)]
        self._to: list[int] = []
        self._room: list[int] = []
        self._price: list[int] = []

    def add(self, tail: int, head: int, room: int, price: int) -> int:
        edge = len(self._to)
        self._out[tail].append(edge)
        self._to.append(head)
        self._room.append(room)
        self._price.append(price)
        self._out[head].append(edge + 1)
        self._to.append(tail)
        self._room.append(0)
        self._price.append(-price)
        return edge

    def is_used(self, edge: int) -> bool:
        return self._room[edge] == 0

    def push_while_negative(self, source: int, sink: int) -> None:
        while True:
            distance, came = self._cheapest_paths(source)
            reach = distance[sink]
            if reach is None or reach >= 0:
                return
            node = sink
            while node != source:
                edge = came[node]
                self._room[edge] -= 1
                self._room[edge ^ 1] += 1
                node = self._to[edge ^ 1]

    def _cheapest_paths(self, source: int) -> tuple[list[int | None], list[int]]:
        distance: list[int | None] = [None] * self._size
        came = [-1] * self._size
        distance[source] = 0
        for _ in range(self._size):
            changed = False
            for node, here in enumerate(distance):
                if here is None:
                    continue
                for edge in self._out[node]:
                    if self._room[edge] == 0:
                        continue
                    head = self._to[edge]
                    there = here + self._price[edge]
                    known = distance[head]
                    if known is None or there < known:
                        distance[head] = there
                        came[head] = edge
                        changed = True
            if not changed:
                break
        return distance, came
