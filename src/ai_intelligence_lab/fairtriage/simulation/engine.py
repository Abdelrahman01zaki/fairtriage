"""The simulation loop: casualties are reported, ambulances carry them away.

At every moment something happens, the loop first takes in everything that
happens at that moment, then sends ambulances while there is a free ambulance
and a casualty it can take. The most urgent casualty goes first. Which
hospital it goes to is decided by the allocator, so a smarter allocator can be
plugged in without touching this loop.

The loop knows only what has been reported so far. A bed is held for a
casualty from the moment it is sent, so a hospital is never over-booked. A
casualty that never gets a place is listed as unserved when the run ends.
"""

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.allocation.greedy import greedy_allocate
from ai_intelligence_lab.allocation.model import Allocation, Allocator, Placement
from ai_intelligence_lab.allocation.validation import validate_allocation
from ai_intelligence_lab.fairtriage.dispatch.dispatcher import Dispatch, arrival_options
from ai_intelligence_lab.fairtriage.dispatch.routing import find_route
from ai_intelligence_lab.fairtriage.domain.casualty import Casualty
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.simulation.events import (
    AmbulanceDelivered,
    AmbulanceFree,
    BedFreed,
    CasualtyReported,
    SimulationEvent,
)
from ai_intelligence_lab.fairtriage.simulation.repositioning import (
    RepositionContext,
    Repositioning,
    return_to_base,
)
from ai_intelligence_lab.fairtriage.simulation.scenario import (
    Scenario,
    SimulationResult,
    Transport,
)
from ai_intelligence_lab.fairtriage.simulation.state import WorldState
from ai_intelligence_lab.fairtriage.simulation.trace import DecisionStep
from ai_intelligence_lab.fairtriage.transport.fair_wait import (
    FairWaitAllocationContext,
    FairWaitAllocator,
)
from ai_intelligence_lab.fairtriage.transport.priority import PriorityRule, by_urgency
from ai_intelligence_lab.fairtriage.transport.problem import (
    build_transport_problem,
    hospital_minutes,
)
from ai_intelligence_lab.simulation.event_queue import EventQueue


def simulate(
    scenario: Scenario,
    *,
    allocator: Allocator | FairWaitAllocator = greedy_allocate,
    repositioning: Repositioning = return_to_base,
    priority: PriorityRule = by_urgency,
    trace: bool = False,
    stay_minutes: float | None = None,
) -> SimulationResult:
    """Run the scenario to the end and return everything that happened.

    ``priority`` decides who is served first; the default is START urgency.
    With ``trace`` the result also lists what the loop knew and what the
    allocator answered at every dispatch. It changes nothing else.
    With ``stay_minutes`` a bed is free again that long after the casualty
    arrives, and the run ends after the last bed is freed. Without it a bed
    stays taken.
    """
    if stay_minutes is not None and (
        isinstance(stay_minutes, bool)
        or not isinstance(stay_minutes, (int, float))
        or not is_finite_number(stay_minutes)
        or stay_minutes <= 0
    ):
        raise ValueError("stay_minutes must be a positive, finite number")
    run = _Run(scenario, allocator, repositioning, priority, trace, stay_minutes)
    return run.execute()


class _Run:
    def __init__(
        self,
        scenario: Scenario,
        allocator: Allocator | FairWaitAllocator,
        repositioning: Repositioning,
        priority: PriorityRule,
        trace: bool,
        stay_minutes: float | None,
    ) -> None:
        self._scenario = scenario
        self._allocator = allocator
        self._repositioning = repositioning
        self._priority = priority
        self._tracing = trace
        self._stay = stay_minutes
        self._steps: list[DecisionStep] = []
        self._hospitals = {item.id: item for item in scenario.hospitals}
        self._queue: EventQueue[SimulationEvent] = EventQueue()
        self._state = WorldState.start(scenario.ambulances, scenario.hospitals)
        self._waiting: dict[str, Casualty] = {}
        self._transports: list[Transport] = []
        # The roads, the scene and the hospitals' places do not change in a run,
        # so these are searched once, at the first plan that needs them.
        self._minutes_to: dict[str, float | None] | None = None
        for casualty in scenario.incident.casualties:
            self._queue.schedule(casualty.reported_at, CasualtyReported(casualty))

    def _order(self, casualty: Casualty) -> tuple[int, float, str]:
        return (self._priority(casualty), casualty.reported_at, casualty.id)

    def execute(self) -> SimulationResult:
        while len(self._queue) > 0:
            first = self._queue.pop()
            now = first.time
            self._apply(first.payload, now)
            while self._queue.peek_time() == now:
                self._apply(self._queue.pop().payload, now)
            self._dispatch(now)

        left = sorted(self._waiting.values(), key=self._order)
        unserved = tuple(casualty.id for casualty in left)

        return SimulationResult(
            tuple(self._transports),
            unserved,
            self._state,
            self._queue.now,
            tuple(self._steps),
        )

    def _apply(self, event: SimulationEvent, now: float) -> None:
        if isinstance(event, CasualtyReported):
            self._waiting[event.casualty.id] = event.casualty
        elif isinstance(event, AmbulanceDelivered):
            self._reposition(event, now)
        elif isinstance(event, BedFreed):
            self._state = self._state.with_discharge(event.hospital_id)
        # AmbulanceFree changes nothing: it only makes the loop decide again.

    def _reposition(self, event: AmbulanceDelivered, now: float) -> None:
        status = self._state.status_of(event.ambulance_id)
        context = RepositionContext(status.ambulance, event.at, len(self._waiting))
        place = self._repositioning(context)

        free_at = now
        if place != event.at:
            route = find_route(self._scenario.network, event.at, place)
            if route is None:
                place = event.at
            else:
                free_at = now + route.minutes

        self._state = self._state.with_ambulance(event.ambulance_id, place, free_at)
        if free_at > now:
            self._queue.schedule(free_at, AmbulanceFree(event.ambulance_id))

    def _dispatch(self, now: float) -> None:
        while self._waiting:
            plan = self._plan(now)
            if plan is None:
                return
            casualty, dispatch, placement, step = plan
            self._send(casualty, dispatch, placement, now)
            if step is not None:
                self._steps.append(step)

    def _plan(
        self, now: float
    ) -> tuple[Casualty, Dispatch, Placement, DecisionStep | None] | None:
        """The next casualty to send, with its ambulance and hospital, if any.

        The fourth item is the decision step, filled only when tracing.
        """
        scenario = self._scenario
        free = self._state.available_ambulances(now)
        options = arrival_options(scenario.network, free, scenario.incident.location)
        if not options:
            return None

        free_beds = {
            item.id: self._state.free_beds(item.id) for item in self._state.hospitals
        }
        if not any(free_beds.values()):
            return None

        waiting = tuple(sorted(self._waiting.values(), key=self._order))
        incident = Incident(scenario.incident.id, scenario.incident.location, waiting)
        if self._minutes_to is None:
            self._minutes_to = hospital_minutes(
                scenario.network, scenario.incident.location, self._state.hospitals
            )
        problem = build_transport_problem(
            scenario.network,
            incident,
            self._state.hospitals,
            priority=self._priority,
            free_beds=free_beds,
            minutes_to=self._minutes_to,
        )
        if isinstance(self._allocator, FairWaitAllocator):
            context = FairWaitAllocationContext.from_problem(
                problem,
                decision_time=now,
                synthetic_categories={
                    casualty.id: casualty.category.name for casualty in waiting
                },
            )
            allocation = self._allocator.allocate(problem, context)
        else:
            allocation = self._allocator(problem)
        validate_allocation(problem, allocation)

        for casualty in waiting:
            placement = allocation.placement_of(casualty.id)
            if placement is not None:
                step: DecisionStep | None = None
                if self._tracing:
                    step = self._step(
                        now, casualty, options[0], placement, waiting, allocation
                    )
                return casualty, options[0], placement, step
        return None

    def _step(
        self,
        now: float,
        casualty: Casualty,
        dispatch: Dispatch,
        placement: Placement,
        waiting: tuple[Casualty, ...],
        allocation: Allocation,
    ) -> DecisionStep:
        return DecisionStep(
            time=now,
            casualty_id=casualty.id,
            ambulance_id=dispatch.ambulance.id,
            hospital_id=placement.resource_id,
            waiting=tuple(item.id for item in waiting),
            free_beds=tuple(
                (item.id, self._state.free_beds(item.id))
                for item in self._state.hospitals
            ),
            planned=tuple(
                (item.demand_id, item.resource_id) for item in allocation.placements
            ),
            unplaced=tuple(
                (item.demand_id, item.reason) for item in allocation.unplaced
            ),
        )

    def _send(
        self, casualty: Casualty, dispatch: Dispatch, placement: Placement, now: float
    ) -> None:
        hospital = self._hospitals[placement.resource_id]
        ambulance_id = dispatch.ambulance.id
        picked_up = now + dispatch.minutes
        delivered = picked_up + placement.cost

        del self._waiting[casualty.id]
        self._state = self._state.with_admission(hospital.id).with_ambulance(
            ambulance_id, hospital.location, delivered
        )
        self._queue.schedule(
            delivered, AmbulanceDelivered(ambulance_id, hospital.location)
        )
        if self._stay is not None:
            self._queue.schedule(delivered + self._stay, BedFreed(hospital.id))
        self._transports.append(
            Transport(
                casualty.id,
                casualty.category,
                ambulance_id,
                hospital.id,
                casualty.reported_at,
                now,
                picked_up,
                delivered,
            )
        )
