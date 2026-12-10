"""Turning an incident into a problem the allocation core can solve.

This is the one place where FairTriage words meet the domain-free core. A
casualty becomes a demand whose priority is its START urgency, a hospital
becomes a resource whose capacity is its beds, and the cost of taking a
casualty to a hospital is the minutes of driving from the scene.

A hospital with no route from the scene gets no cost, so no allocator can send
a casualty there. Expectant (black) casualties are kept: they come last in
urgency, so they only get a bed that nobody more urgent needs.
"""

from collections.abc import Iterable, Mapping

from ai_intelligence_lab.allocation.model import AllocationProblem, Demand, Resource
from ai_intelligence_lab.environments.road_network import RoadNetwork
from ai_intelligence_lab.fairtriage.dispatch.routing import find_route
from ai_intelligence_lab.fairtriage.domain.hospital import Hospital
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.transport.priority import PriorityRule, by_urgency


def hospital_minutes(
    network: RoadNetwork, location: str, hospitals: Iterable[Hospital]
) -> dict[str, float | None]:
    """Driving minutes from ``location`` to each hospital, None when cut off."""
    minutes: dict[str, float | None] = {}
    for hospital in hospitals:
        route = find_route(network, location, hospital.location)
        minutes[hospital.id] = None if route is None else route.minutes
    return minutes


def build_transport_problem(
    network: RoadNetwork,
    incident: Incident,
    hospitals: Iterable[Hospital],
    *,
    priority: PriorityRule = by_urgency,
    free_beds: Mapping[str, int] | None = None,
    minutes_to: Mapping[str, float | None] | None = None,
) -> AllocationProblem:
    """The problem of taking the incident's casualties to the hospitals.

    ``priority`` says how urgent each casualty is; the default is START urgency.
    ``free_beds`` gives the beds still free in each hospital; without it every
    bed is free. A full hospital stays in the problem with no room.
    ``minutes_to`` is what ``hospital_minutes`` returned for this network, scene
    and hospitals; without it the routes are searched here.
    """
    fleet = tuple(hospitals)
    demands = tuple(
        Demand(
            casualty.id,
            priority(casualty),
            casualty.reported_at,
            casualty.needs,
        )
        for casualty in incident.casualties
    )
    resources = tuple(
        Resource(
            hospital.id,
            hospital.beds if free_beds is None else free_beds[hospital.id],
            hospital.specialties,
        )
        for hospital in fleet
    )

    if minutes_to is None:
        minutes_to = hospital_minutes(network, incident.location, fleet)

    cost: dict[tuple[str, str], float] = {}
    for hospital in fleet:
        minutes = minutes_to[hospital.id]
        if minutes is None:
            continue
        for casualty in incident.casualties:
            cost[(casualty.id, hospital.id)] = minutes

    return AllocationProblem(demands, resources, cost)
