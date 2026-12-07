"""Turn a scenario and a simulation result into plain, JSON-ready dicts.

These are pure functions. They add no numbers of their own: every value is read
from the scenario or the result, so what a page shows is what the engine ran.
"""

from typing import Any

from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
)


def scenario_to_dict(scenario: Scenario) -> dict[str, Any]:
    """The map, the hospitals, the ambulances and the casualties of a scenario."""
    network = scenario.network
    incident = scenario.incident
    return {
        "incident": {"id": incident.id, "location": incident.location},
        "junctions": [{"id": j.id, "x": j.x, "y": j.y} for j in network.junctions],
        "roads": [
            {
                "source": r.source,
                "target": r.target,
                "minutes": r.minutes,
                "two_way": r.two_way,
            }
            for r in network.roads
        ],
        "hospitals": [
            {
                "id": h.id,
                "location": h.location,
                "beds": h.beds,
                "specialties": sorted(h.specialties),
            }
            for h in scenario.hospitals
        ],
        "ambulances": [{"id": a.id, "base": a.base} for a in scenario.ambulances],
        "casualties": [
            {
                "id": c.id,
                "category": c.category.name,
                "reported_at": c.reported_at,
                "needs": sorted(c.needs),
            }
            for c in incident.casualties
        ],
    }


def result_to_dict(result: SimulationResult) -> dict[str, Any]:
    """Every transport with its step times, who was left unserved, and the end."""
    return {
        "transports": [
            {
                "casualty_id": t.casualty_id,
                "category": t.category.name,
                "ambulance_id": t.ambulance_id,
                "hospital_id": t.hospital_id,
                "reported_at": t.reported_at,
                "dispatched_at": t.dispatched_at,
                "picked_up_at": t.picked_up_at,
                "delivered_at": t.delivered_at,
                "waited": t.waited,
                "time_to_hospital": t.time_to_hospital,
            }
            for t in result.transports
        ],
        "unserved": list(result.unserved),
        "end_time": result.end_time,
    }


def trace_to_list(result: SimulationResult) -> list[dict[str, Any]]:
    """What the loop knew and what the allocator answered, one entry per dispatch."""
    return [
        {
            "time": s.time,
            "casualty_id": s.casualty_id,
            "ambulance_id": s.ambulance_id,
            "hospital_id": s.hospital_id,
            "waiting": list(s.waiting),
            "free_beds": [{"hospital_id": h, "beds": n} for h, n in s.free_beds],
            "planned": [{"casualty_id": c, "hospital_id": h} for c, h in s.planned],
            "unplaced": [{"casualty_id": c, "reason": r} for c, r in s.unplaced],
        }
        for s in result.trace
    ]
