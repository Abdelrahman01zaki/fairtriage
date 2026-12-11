"""How fairly one simulation run treated its casualties.

Casualties are compared only with others of the same START category. A red
casualty waiting less than a green one is the medical order, not unfairness.
What counts as unfair is two casualties of the same category who waited very
different times, or who were never served at all.

Waiting time is the time from being reported until an ambulance reached the
casualty, as ``Transport.waited`` states it.
"""

import math
import statistics
from collections.abc import Sequence
from dataclasses import dataclass

from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.simulation.scenario import SimulationResult


def _require_non_negative_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if value < 0:
        raise ValueError(f"{name} cannot be negative")
    return value


def _require_finite_non_negative(value: object, name: str) -> float:
    message = f"{name} must be a finite real number of zero or more"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(message)
    try:
        finite_value = float(value)
    except OverflowError:
        raise ValueError(message) from None
    if not math.isfinite(finite_value) or finite_value < 0:
        raise ValueError(message)
    return finite_value


def _require_optional_finite_non_negative(value: object, name: str) -> float | None:
    if value is None:
        return None
    return _require_finite_non_negative(value, name)


def _require_optional_gini(value: object, name: str = "gini") -> float | None:
    if value is None:
        return None
    gini_value = _require_finite_non_negative(value, name)
    if gini_value > 1.0:
        raise ValueError(f"{name} must be between 0 and 1")
    return gini_value


def _safe_median(values: Sequence[float]) -> float:
    """Median of finite non-negative values without overflowing on averaging."""
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        raise ValueError("median needs at least one value")
    if count % 2:
        return ordered[count // 2]
    low = ordered[count // 2 - 1]
    high = ordered[count // 2]
    return low + (high - low) / 2.0


def gini(values: Sequence[float]) -> float:
    """Inequality of ``values``: 0 when all are equal, near 1 when one has all.

    An empty list, a single value, or a list of zeros has no inequality. Values
    are scaled by their maximum before summing so extreme finite magnitudes do
    not overflow intermediate arithmetic.
    """
    ordered = sorted(
        _require_finite_non_negative(value, "gini value") for value in values
    )
    count = len(ordered)
    if count <= 1:
        return 0.0
    scale = ordered[-1]
    if scale == 0.0:
        return 0.0
    scaled = [value / scale for value in ordered]
    total = math.fsum(scaled)
    numerator = math.fsum(
        (2 * rank - count - 1) * value for rank, value in enumerate(scaled, start=1)
    )
    # Rounding can leave a tiny negative number for equal values.
    return max(0.0, min(1.0, numerator / (count * total)))


@dataclass(frozen=True, slots=True)
class CategoryFairness:
    """How one START category fared.

    Waits and times to hospital are None when nobody was served. Every wait,
    time and gini here is over the transported casualties only. Gini is None
    for fewer than two transported observations (though legacy records may hold
    a stored value). ``served_fraction`` is None when ``transported + unserved``
    is zero. Read gini together with ``served_fraction``: a policy that serves
    fewer can look better.
    """

    category: TriageCategory
    transported: int
    unserved: int
    mean_wait: float | None
    median_wait: float | None
    worst_wait: float | None
    gini: float | None
    mean_to_hospital: float | None = None
    worst_to_hospital: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.category, TriageCategory):
            raise ValueError("category must be a TriageCategory")
        _require_non_negative_int(self.transported, "transported")
        _require_non_negative_int(self.unserved, "unserved")
        _require_optional_finite_non_negative(self.mean_wait, "mean_wait")
        _require_optional_finite_non_negative(self.median_wait, "median_wait")
        _require_optional_finite_non_negative(self.worst_wait, "worst_wait")
        _require_optional_gini(self.gini)
        _require_optional_finite_non_negative(self.mean_to_hospital, "mean_to_hospital")
        _require_optional_finite_non_negative(
            self.worst_to_hospital, "worst_to_hospital"
        )

    @property
    def served_fraction(self) -> float | None:
        """Share of this category's casualties that were transported, or None."""
        total = self.transported + self.unserved
        return self.transported / total if total else None


@dataclass(frozen=True, slots=True)
class FairnessReport:
    """One row per category that has casualties, most urgent category first."""

    categories: tuple[CategoryFairness, ...]

    @property
    def unserved_total(self) -> int:
        return sum(item.unserved for item in self.categories)

    def category(self, category: TriageCategory) -> CategoryFairness | None:
        for item in self.categories:
            if item.category is category:
                return item
        return None


def fairness_report(incident: Incident, result: SimulationResult) -> FairnessReport:
    """Measure ``result`` against the casualties of ``incident``."""
    known = {casualty.id: casualty for casualty in incident.casualties}
    waits: dict[TriageCategory, list[float]] = {}
    trips: dict[TriageCategory, list[float]] = {}
    unserved: dict[TriageCategory, int] = {}

    for transport in result.transports:
        casualty = known.get(transport.casualty_id)
        if casualty is None:
            raise ValueError(f"unknown casualty {transport.casualty_id!r}")
        if casualty.category is not transport.category:
            raise ValueError(
                f"casualty {casualty.id!r} is {casualty.category.name} "
                f"but was transported as {transport.category.name}"
            )
        waits.setdefault(casualty.category, []).append(transport.waited)
        trips.setdefault(casualty.category, []).append(transport.time_to_hospital)

    for casualty_id in result.unserved:
        casualty = known.get(casualty_id)
        if casualty is None:
            raise ValueError(f"unknown casualty {casualty_id!r}")
        unserved[casualty.category] = unserved.get(casualty.category, 0) + 1

    present = {casualty.category for casualty in incident.casualties}
    rows: list[CategoryFairness] = []
    for category in sorted(present, key=lambda item: item.urgency):
        values = waits.get(category, [])
        trip = trips.get(category, [])
        rows.append(
            CategoryFairness(
                category,
                len(values),
                unserved.get(category, 0),
                statistics.mean(values) if values else None,
                _safe_median(values) if values else None,
                max(values) if values else None,
                gini(values) if len(values) >= 2 else None,
                statistics.mean(trip) if trip else None,
                max(trip) if trip else None,
            )
        )
    return FairnessReport(tuple(rows))


def waits_to_horizon(
    incident: Incident, result: SimulationResult, horizon: float
) -> dict[TriageCategory, tuple[float, ...]]:
    """Each casualty's wait, with the clock stopped at ``horizon``.

    ``horizon`` is in minutes since the incident began. A casualty never served,
    or served after it, counts as ``horizon - reported_at``: nobody drops out of
    the measure because a policy left them unserved.
    """
    try:
        _require_finite_non_negative(horizon, "horizon")
    except ValueError:
        raise ValueError("horizon must be a finite time above zero") from None
    if horizon <= 0:
        raise ValueError("horizon must be a finite time above zero")
    known = {casualty.id for casualty in incident.casualties}
    served = {transport.casualty_id: transport for transport in result.transports}
    stranger = set(served) - known
    if stranger:
        raise ValueError(f"unknown casualty {sorted(stranger)[0]!r}")

    waits: dict[TriageCategory, list[float]] = {}
    for casualty in incident.casualties:
        if casualty.reported_at > horizon:
            raise ValueError(f"casualty {casualty.id!r} was reported after the horizon")
        cap = horizon - casualty.reported_at
        transport = served.get(casualty.id)
        wait = cap if transport is None else min(transport.waited, cap)
        waits.setdefault(casualty.category, []).append(wait)
    return {
        category: tuple(waits[category])
        for category in sorted(waits, key=lambda item: item.urgency)
    }


@dataclass(frozen=True, slots=True)
class HorizonWaits:
    """One category's waits over every casualty, with the clock stopped at a horizon.

    ``gini`` is None for a single casualty: one value has no inequality to measure.
    Equal waits give 0.0 even when nobody was served, so read it together with
    ``served_fraction``: it says how evenly the waiting was shared, not whether
    anyone was helped.
    """

    category: TriageCategory
    count: int
    mean_wait: float
    gini: float | None

    def __post_init__(self) -> None:
        if not isinstance(self.category, TriageCategory):
            raise ValueError("category must be a TriageCategory")
        _require_non_negative_int(self.count, "count")
        _require_finite_non_negative(self.mean_wait, "mean_wait")
        _require_optional_gini(self.gini)


def horizon_fairness(
    incident: Incident, result: SimulationResult, horizon: float
) -> tuple[HorizonWaits, ...]:
    """Mean wait and gini per category over all casualties, most urgent first."""
    return tuple(
        HorizonWaits(
            category,
            len(values),
            statistics.mean(values),
            gini(values) if len(values) >= 2 else None,
        )
        for category, values in waits_to_horizon(incident, result, horizon).items()
    )
