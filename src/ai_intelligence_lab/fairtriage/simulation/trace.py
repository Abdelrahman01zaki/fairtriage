"""A record of why each ambulance was sent where it was sent.

One step is written every time the loop sends an ambulance. It holds what the
loop knew at that moment and what the allocator answered, so a run can be read
decision by decision. Recording is off unless asked for, and it never changes
what the simulation does.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DecisionStep:
    """What the loop knew and what the allocator answered, at one dispatch.

    ``waiting`` lists the casualties waiting, most urgent first. ``free_beds``
    gives every hospital with the beds still free before this casualty took
    one. ``planned`` is every casualty the allocator gave a hospital, in the
    order it returned them. ``unplaced`` is every casualty it gave none, with
    the reason it gave.
    """

    time: float
    casualty_id: str
    ambulance_id: str
    hospital_id: str
    waiting: tuple[str, ...]
    free_beds: tuple[tuple[str, int], ...]
    planned: tuple[tuple[str, str], ...]
    unplaced: tuple[tuple[str, str], ...]
