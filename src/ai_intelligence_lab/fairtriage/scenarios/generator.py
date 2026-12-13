"""Seeded random scenarios, so policies can be compared on many incidents.

The same spec and the same seed always give the same scenario, on any run
and any machine. Nothing here iterates over a set, because the order of a
set of strings changes from one Python run to the next.

The sizes and the default category weights are illustrative. They are not
drawn from real incident data and must not be read as typical of real
incidents. A result is only worth stating over a range of specs.
"""

import math
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.environments.road_network import Junction, Road, RoadNetwork
from ai_intelligence_lab.fairtriage.domain.ambulance import Ambulance
from ai_intelligence_lab.fairtriage.domain.casualty import Casualty
from ai_intelligence_lab.fairtriage.domain.hospital import Hospital
from ai_intelligence_lab.fairtriage.domain.incident import Incident
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.simulation.scenario import Scenario

# Junctions are placed in a square of this side. One unit of distance is one
# minute of driving, with at least one minute for any road.
_AREA = 30.0

_EQUAL_WEIGHTS = tuple((category, 1.0) for category in TriageCategory)

# The one specialty a special hospital offers and a casualty may need.
_SPECIALTY: frozenset[str] = frozenset({"burns"})


def _require_strict_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_finite_real(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number")
    if not is_finite_number(value):
        raise ValueError(f"{name} must be a finite real number")
    return float(value)


@dataclass(frozen=True, slots=True)
class FixedQuotaConfig:
    """Immutable canonical fixed-quota configuration."""

    quotas: tuple[tuple[TriageCategory, int], ...]

    def __post_init__(self) -> None:
        quotas = tuple(self.quotas)
        seen: set[TriageCategory] = set()
        for category, count in quotas:
            if not isinstance(category, TriageCategory):
                raise ValueError("quota keys must be TriageCategory values")
            if category in seen:
                raise ValueError(f"category {category.name} is quotaed twice")
            seen.add(category)
            if isinstance(count, bool) or not isinstance(count, int):
                raise ValueError(f"quota for {category.name} must be an integer")
            if count < 0:
                raise ValueError(f"quota for {category.name} must be non-negative")
        if len(seen) != len(tuple(TriageCategory)):
            raise ValueError("fixed quotas must contain every supported category")
        object.__setattr__(self, "quotas", quotas)

    def as_dict(self) -> dict[str, int]:
        return {category.name: count for category, count in self.quotas}


@dataclass(frozen=True, slots=True)
class ScenarioSpec:
    """What kind of scenario to draw. Every default is illustrative only."""

    casualties: int = 12
    hospitals: int = 3
    beds_per_hospital: int = 4
    ambulances: int = 3
    junctions: int = 12
    extra_roads: int = 4
    report_window: float = 20.0
    category_weights: tuple[tuple[TriageCategory, float], ...] = _EQUAL_WEIGHTS
    special_hospitals: int = 0
    special_need_share: float = 0.0
    # Minutes a bed stays taken after its casualty arrives; None keeps it taken.
    stay_minutes: float | None = None

    def __post_init__(self) -> None:
        for name in (
            "casualties",
            "hospitals",
            "beds_per_hospital",
            "ambulances",
            "junctions",
            "extra_roads",
            "special_hospitals",
        ):
            _require_strict_int(getattr(self, name), name)
        for name in ("casualties", "hospitals", "beds_per_hospital", "ambulances"):
            if getattr(self, name) < 1:
                raise ValueError(f"{name} must be at least 1")
        if self.junctions < 2:
            raise ValueError("junctions must be at least 2")
        if self.hospitals > self.junctions - 1:
            raise ValueError(
                "every hospital needs its own junction, apart from the scene"
            )

        if not 0 <= self.special_hospitals <= self.hospitals:
            raise ValueError("special_hospitals must be between 0 and hospitals")
        share = _require_finite_real(self.special_need_share, "special_need_share")
        if not 0.0 <= share <= 1.0:
            raise ValueError("special_need_share must be between 0 and 1")
        if share > 0 and self.special_hospitals == 0:
            raise ValueError("a need that no hospital offers cannot be met")

        pairs = self.junctions * (self.junctions - 1) // 2
        most = pairs - (self.junctions - 1)
        if not 0 <= self.extra_roads <= most:
            raise ValueError(f"extra_roads must be between 0 and {most}")
        window = _require_finite_real(self.report_window, "report_window")
        if window < 0:
            raise ValueError("report_window must be a finite time of zero or more")
        stay = self.stay_minutes
        if stay is not None:
            stay_value = _require_finite_real(stay, "stay_minutes")
            if stay_value <= 0:
                raise ValueError("stay_minutes must be a positive, finite number")

        weights = tuple(self.category_weights)
        if not weights:
            raise ValueError("category_weights cannot be empty")
        seen: set[TriageCategory] = set()
        for category, weight in weights:
            if not isinstance(category, TriageCategory):
                raise ValueError("category_weights must name TriageCategory values")
            if category in seen:
                raise ValueError(f"category {category.name} is weighted twice")
            seen.add(category)
            weight_value = _require_finite_real(weight, "category weight")
            if weight_value < 0:
                raise ValueError("a category weight must be finite and zero or more")
        total_weight = sum(weight for _, weight in weights)
        if not is_finite_number(total_weight):
            raise ValueError("category weight total must be finite")
        if total_weight <= 0:
            raise ValueError("at least one category needs a weight above zero")
        object.__setattr__(self, "category_weights", weights)


def _validated_fixed_quotas(
    quotas: Mapping[TriageCategory, int],
) -> tuple[tuple[TriageCategory, int], ...]:
    if not isinstance(quotas, Mapping):
        raise ValueError("quotas must be a mapping")

    # Normalize through the Mapping interface once, then reject any category
    # repeated in item iteration rather than silently overwriting it.
    normalized = tuple(quotas.items())
    seen: set[TriageCategory] = set()
    for category, count in normalized:
        if not isinstance(category, TriageCategory):
            raise ValueError("quota keys must be TriageCategory values")
        if category in seen:
            raise ValueError(f"category {category.name} is quotaed twice")
        seen.add(category)
        if isinstance(count, bool) or not isinstance(count, int):
            raise ValueError(f"quota for {category.name} must be an integer")
        if count < 0:
            raise ValueError(f"quota for {category.name} must be non-negative")

    missing = tuple(category for category in TriageCategory if category not in seen)
    if missing:
        names = ", ".join(category.name for category in missing)
        raise ValueError(f"quotas are missing supported categories: {names}")
    if sum(count for _, count in normalized) == 0:
        raise ValueError("fixed quotas need at least one casualty")

    return tuple((category, count) for category, count in normalized)


def normalize_fixed_quotas(
    spec: ScenarioSpec,
    quotas: Mapping[TriageCategory, int] | FixedQuotaConfig,
) -> FixedQuotaConfig:
    """Normalize caller-owned quota data once into immutable canonical form."""
    if isinstance(quotas, FixedQuotaConfig):
        order = {category: index for index, category in enumerate(TriageCategory)}
        normalized = tuple(sorted(quotas.quotas, key=lambda item: order[item[0]]))
        quota_total = sum(count for _, count in normalized)
        if quota_total != spec.casualties:
            raise ValueError(
                "fixed quota total must equal spec.casualties "
                f"({quota_total} != {spec.casualties})"
            )
        return FixedQuotaConfig(normalized)
    validated = validate_fixed_quotas(spec, quotas)
    return FixedQuotaConfig(validated)


def validate_fixed_quotas(
    spec: ScenarioSpec,
    quotas: Mapping[TriageCategory, int],
) -> tuple[tuple[TriageCategory, int], ...]:
    """Validate fixed quotas and return deterministic category/name order."""
    normalized = _validated_fixed_quotas(quotas)
    quota_total = sum(count for _, count in normalized)
    if quota_total != spec.casualties:
        raise ValueError(
            "fixed quota total must equal spec.casualties "
            f"({quota_total} != {spec.casualties})"
        )
    order = {category: index for index, category in enumerate(TriageCategory)}
    return tuple(sorted(normalized, key=lambda item: order[item[0]]))


def generate_fixed_quota_scenario(
    spec: ScenarioSpec,
    *,
    quotas: Mapping[TriageCategory, int] | FixedQuotaConfig,
    seed: int = 0,
) -> Scenario:
    """Generate a scenario with exact casualty counts for every category.

    The supplied quotas determine exact category counts; ``spec.category_weights``
    is not used for category selection in fixed-quota generation. The existing
    probabilistic ``generate_scenario`` API continues to use category weights.
    Fixed-quota generation uses the same network, hospital, ambulance, and needs
    rules, with category assignment from ``f"{seed}:fixed-quota-categories"`` and
    other stochastic details from ``f"{seed}:fixed-quota-details"``.
    """
    seed_value = _require_strict_int(seed, "seed")
    if seed_value < 0:
        raise ValueError("seed cannot be negative")
    if not isinstance(spec, ScenarioSpec):
        raise ValueError("spec must be a ScenarioSpec")

    config = normalize_fixed_quotas(spec, quotas)
    quota_items = config.quotas

    rng = random.Random(f"{seed_value}:fixed-quota-details")
    category_rng = random.Random(f"{seed_value}:fixed-quota-categories")
    needs_rng = random.Random(f"{seed_value}:needs")
    special = needs_rng.sample(range(spec.hospitals), spec.special_hospitals)
    network = _network(spec, rng)
    names = [junction.id for junction in network.junctions]

    scene = rng.choice(names)
    others = [name for name in names if name != scene]
    sites = rng.sample(others, spec.hospitals)
    hospitals = tuple(
        Hospital(
            f"H{number}",
            site,
            spec.beds_per_hospital,
            _SPECIALTY if number - 1 in special else frozenset(),
        )
        for number, site in enumerate(sites, start=1)
    )

    bases = rng.choices(names, k=spec.ambulances)
    ambulances = tuple(
        Ambulance(f"A{number}", base) for number, base in enumerate(bases, start=1)
    )

    categories = [category for category, count in quota_items for _ in range(count)]
    category_rng.shuffle(categories)
    casualties = tuple(
        Casualty(
            f"C{number}",
            category,
            round(rng.uniform(0.0, spec.report_window), 1),
            _needs(needs_rng, spec.special_need_share),
        )
        for number, category in enumerate(categories, start=1)
    )

    incident = Incident(f"S{seed_value}", scene, casualties)
    return Scenario(network, incident, hospitals, ambulances)


def generate_scenario_for_experiment(
    spec: ScenarioSpec,
    *,
    seed: int,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None = None,
    probabilistic_generator: Callable[..., Scenario] | None = None,
) -> Scenario:
    """Select fixed-quota or legacy probabilistic scenario generation once."""
    seed_value = _require_strict_int(seed, "seed")
    if seed_value < 0:
        raise ValueError("seed cannot be negative")
    if fixed_quotas is None:
        generator = probabilistic_generator or generate_scenario
        return generator(spec, seed=seed_value)
    config = normalize_fixed_quotas(spec, fixed_quotas)
    return generate_fixed_quota_scenario(spec, quotas=config, seed=seed_value)


def fixed_quota_generation_metadata(
    spec: ScenarioSpec,
    seed: int,
    fixed_quotas: Mapping[TriageCategory, int] | FixedQuotaConfig | None,
) -> dict[str, object]:
    """Return provenance for one scenario-generation configuration."""
    seed_value = _require_strict_int(seed, "seed")
    if fixed_quotas is None:
        return {
            "mode": "probabilistic",
            "quotas": None,
            "random_streams": {
                "main": str(seed_value),
                "needs": f"{seed_value}:needs",
            },
        }
    config = normalize_fixed_quotas(spec, fixed_quotas)
    return {
        "mode": "fixed_quota",
        "quotas": config.as_dict(),
        "random_streams": {
            "category": f"{seed_value}:fixed-quota-categories",
            "details": f"{seed_value}:fixed-quota-details",
            "needs": f"{seed_value}:needs",
        },
    }


def generate_scenario(spec: ScenarioSpec, *, seed: int = 0) -> Scenario:
    """Draw one scenario. The same ``spec`` and ``seed`` give the same one."""
    seed_value = _require_strict_int(seed, "seed")
    if seed_value < 0:
        raise ValueError("seed cannot be negative")
    rng = random.Random(seed_value)
    # Needs have their own stream, so adding them moves no draw of the main one.
    needs_rng = random.Random(f"{seed_value}:needs")
    special = needs_rng.sample(range(spec.hospitals), spec.special_hospitals)
    network = _network(spec, rng)
    names = [junction.id for junction in network.junctions]

    scene = rng.choice(names)
    others = [name for name in names if name != scene]
    sites = rng.sample(others, spec.hospitals)
    hospitals = tuple(
        Hospital(
            f"H{number}",
            site,
            spec.beds_per_hospital,
            _SPECIALTY if number - 1 in special else frozenset(),
        )
        for number, site in enumerate(sites, start=1)
    )

    bases = rng.choices(names, k=spec.ambulances)
    ambulances = tuple(
        Ambulance(f"A{number}", base) for number, base in enumerate(bases, start=1)
    )

    # A zero weight can never be drawn, so such a category is left out.
    kinds = [category for category, weight in spec.category_weights if weight > 0]
    weights = [weight for _, weight in spec.category_weights if weight > 0]
    categories = rng.choices(kinds, weights=weights, k=spec.casualties)
    casualties = tuple(
        Casualty(
            f"C{number}",
            category,
            round(rng.uniform(0.0, spec.report_window), 1),
            _needs(needs_rng, spec.special_need_share),
        )
        for number, category in enumerate(categories, start=1)
    )

    incident = Incident(f"S{seed}", scene, casualties)
    return Scenario(network, incident, hospitals, ambulances)


def _needs(rng: random.Random, share: float) -> frozenset[str]:
    return _SPECIALTY if rng.random() < share else frozenset()


def _gap(first: Junction, second: Junction) -> float:
    return math.hypot(first.x - second.x, first.y - second.y)


def _nearest_earlier(junctions: tuple[Junction, ...], later: int) -> int:
    """Index of the closest junction before ``later``; the lower index on a tie."""
    return min(
        range(later),
        key=lambda earlier: (_gap(junctions[earlier], junctions[later]), earlier),
    )


def _network(spec: ScenarioSpec, rng: random.Random) -> RoadNetwork:
    """A connected road network.

    Each junction after the first is joined to the nearest one before it, which
    makes a tree, so every junction can be reached. Then ``extra_roads`` more
    roads are added between junctions that are not yet joined.
    """
    junctions = tuple(
        Junction(
            f"J{number}",
            round(rng.uniform(0.0, _AREA), 1),
            round(rng.uniform(0.0, _AREA), 1),
        )
        for number in range(1, spec.junctions + 1)
    )

    links = [
        (_nearest_earlier(junctions, later), later)
        for later in range(1, len(junctions))
    ]
    joined = set(links)  # only asked "is this pair in it", never iterated
    free = [
        (first, second)
        for first in range(len(junctions))
        for second in range(first + 1, len(junctions))
        if (first, second) not in joined
    ]
    links += rng.sample(free, spec.extra_roads)

    roads = tuple(
        Road(
            junctions[first].id,
            junctions[second].id,
            max(1.0, round(_gap(junctions[first], junctions[second]), 1)),
        )
        for first, second in links
    )
    return RoadNetwork(junctions, roads)
