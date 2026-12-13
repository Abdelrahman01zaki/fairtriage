"""Pair the records of two policies by seed and take one difference per seed.

Both policies ran on the same scenario for each seed, so the difference of a
metric on that seed is a paired difference. The list it returns is what
``paired_summary`` takes.
"""

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

Metric = Callable[[RunRecord], float | None]


@dataclass(frozen=True, slots=True)
class AtomicMacroEligibility:
    """Why one scenario/policy pair is eligible or excluded atomically."""

    eligible: bool
    reason: str
    categories: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class MacroPairClassification:
    """One seed's atomic macro classification and, if eligible, its difference."""

    seed: int
    eligibility: AtomicMacroEligibility
    difference: float | None


def _require_finite_real(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be finite")
    if not is_finite_number(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


def category_served_fraction(category: TriageCategory) -> Metric:
    """Share of ``category``'s casualties that were transported, or None if absent."""

    def measure(record: RunRecord) -> float | None:
        for item in record.categories:
            if item.category is category:
                return item.served_fraction
        return None

    return measure


def category_horizon_wait(category: TriageCategory) -> Metric:
    """Mean wait of ``category`` over every casualty, clock stopped at
    the run's horizon, or None if the record has no such category.

    Unlike ``category_served_fraction``, this covers unserved casualties
    too (``RunRecord.horizon_waits``), so it can show waiting move
    between categories even when nobody's served count changed.
    """

    def measure(record: RunRecord) -> float | None:
        for item in record.horizon_waits:
            if item.category is category:
                return item.mean_wait
        return None

    return measure


def category_gini(category: TriageCategory) -> Metric:
    """Transported-only wait Gini for ``category``, or None if undefined.

    The stored Gini predates the benchmark record, so use ``transported`` as
    the validity guard. This also handles historical rows that stored 0.0 for
    fewer than two observations.
    """

    def measure(record: RunRecord) -> float | None:
        for item in record.categories:
            if item.category is category:
                return item.gini if item.transported >= 2 else None
        return None

    return measure


def category_horizon_gini(category: TriageCategory) -> Metric:
    """Horizon-capped wait Gini for all of ``category``'s casualties.

    Returns None when the category is absent or fewer than two horizon waits
    were recorded.
    """

    def measure(record: RunRecord) -> float | None:
        for item in record.horizon_waits:
            if item.category is category:
                return item.gini if item.count >= 2 else None
        return None

    return measure


def macro_horizon_gini(record: RunRecord) -> float | None:
    """Equal-weight mean horizon-Gini across all four synthetic categories.

    ``None`` is returned unless every category exists with at least two horizon
    observations and every resulting Gini is finite and valid. The returned value
    is a macro-average only; no category is silently dropped or imputed.
    """
    values: list[float] = []
    for category in TriageCategory:
        measure = category_horizon_gini(category)
        value = measure(record)
        if value is None:
            return None
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not is_finite_number(value)
        ):
            return None
        finite = float(value)
        if not 0.0 <= finite <= 1.0:
            return None
        values.append(finite)
    if len(values) != len(tuple(TriageCategory)):
        return None
    result = math.fsum(values) / len(values)
    return result if is_finite_number(result) else None


def macro_horizon_gini_pair_difference(
    fair_wait_record: RunRecord,
    greedy_record: RunRecord,
) -> float | None:
    """FairWait-minus-Greedy macro horizon-Gini, or None if either macro is invalid."""
    fair_wait = macro_horizon_gini(fair_wait_record)
    greedy = macro_horizon_gini(greedy_record)
    if fair_wait is None or greedy is None:
        return None
    difference = fair_wait - greedy
    return difference if is_finite_number(difference) else None


def total_horizon_wait(record: RunRecord) -> float | None:
    """Total wait of every casualty, clock stopped at the run's horizon.

    Each category's ``count`` times its ``mean_wait``, added up. None if the
    record has no horizon waits. Raises OverflowError if any product or the sum
    exceeds finite float range.
    """
    if not record.horizon_waits:
        return None
    terms: list[float] = []
    for item in record.horizon_waits:
        if isinstance(item.count, bool) or not isinstance(item.count, int):
            raise ValueError("horizon wait count must be an integer")
        if item.count < 0:
            raise ValueError("horizon wait count cannot be negative")
        mean_wait = _require_finite_real(item.mean_wait, "mean_wait")
        if mean_wait < 0:
            raise ValueError("horizon wait mean_wait cannot be negative")
        try:
            term = item.count * mean_wait
        except OverflowError:
            raise OverflowError(
                "total_horizon_wait product exceeded finite float range"
            ) from None
        if not is_finite_number(term):
            raise OverflowError(
                "total_horizon_wait product exceeded finite float range"
            )
        terms.append(term)
    total = math.fsum(terms)
    if not is_finite_number(total):
        raise OverflowError("total_horizon_wait sum exceeded finite float range")
    return total


DEFAULT_METRIC = "red_served"
METRIC_NAMES = (
    DEFAULT_METRIC,
    "red_wait",
    "black_wait",
    "total_wait",
    "macro_horizon_gini",
)
GRID_METRIC_NAMES = (
    METRIC_NAMES
    + tuple(f"{category.name.lower()}_gini" for category in TriageCategory)
    + tuple(f"{category.name.lower()}_horizon_gini" for category in TriageCategory)
)


def metric_by_name(name: str) -> Metric:
    """The metric a command-line ``--metric`` name stands for."""
    if name == "red_served":
        return category_served_fraction(TriageCategory.RED)
    if name == "red_wait":
        return category_horizon_wait(TriageCategory.RED)
    if name == "black_wait":
        return category_horizon_wait(TriageCategory.BLACK)
    if name == "total_wait":
        return total_horizon_wait
    if name == "macro_horizon_gini":
        return macro_horizon_gini
    for category in TriageCategory:
        category_name = category.name.lower()
        if name == f"{category_name}_gini":
            return category_gini(category)
        if name == f"{category_name}_horizon_gini":
            return category_horizon_gini(category)
    raise ValueError(f"unknown metric {name!r}; choose from {GRID_METRIC_NAMES}")


def paired_values(
    records: Iterable[RunRecord],
    spec_name: str,
    first: str,
    second: str,
    metric: Metric,
) -> list[tuple[float | None, float | None]]:
    """``metric`` under ``first`` and under ``second``, one pair per seed.

    Seeds come out in increasing order. A pair keeps its None values. A seed
    missing under one policy, a policy that ran a seed twice, or two records
    of one seed from different specs are errors, not gaps.
    """
    if first == second:
        raise ValueError("compare two different policies")

    by_seed: dict[int, dict[str, RunRecord]] = {}
    for record in records:
        if record.spec_name != spec_name:
            continue
        if record.policy_name not in (first, second):
            continue
        slot = by_seed.setdefault(record.seed, {})
        if record.policy_name in slot:
            raise ValueError(
                f"seed {record.seed} has two records for policy {record.policy_name!r}"
            )
        slot[record.policy_name] = record

    values: list[tuple[float | None, float | None]] = []
    for seed in sorted(by_seed):
        slot = by_seed[seed]
        if len(slot) != 2:
            raise ValueError(f"seed {seed} was not run under both policies")
        if slot[first].spec_hash != slot[second].spec_hash:
            raise ValueError(f"seed {seed} was run on different specs")
        values.append((metric(slot[first]), metric(slot[second])))
    return values


def atomic_macro_eligibility(
    fair_wait_record: RunRecord,
    greedy_record: RunRecord,
) -> AtomicMacroEligibility:
    """Require all four categories and eight valid horizon-Ginis atomically."""
    if fair_wait_record.spec_name != greedy_record.spec_name:
        return AtomicMacroEligibility(False, "pair_spec_name_mismatch", ())
    if fair_wait_record.seed != greedy_record.seed:
        return AtomicMacroEligibility(False, "pair_seed_mismatch", ())
    if fair_wait_record.spec_hash != greedy_record.spec_hash:
        return AtomicMacroEligibility(False, "pair_spec_hash_mismatch", ())

    category_status: list[tuple[str, str]] = []
    eligible = True
    for category in TriageCategory:
        for policy_name, record in (
            ("fair_wait", fair_wait_record),
            ("greedy", greedy_record),
        ):
            horizon_row = next(
                (item for item in record.horizon_waits if item.category is category),
                None,
            )
            if horizon_row is None:
                category_status.append(
                    (category.name, f"{policy_name}:missing_category")
                )
                eligible = False
                continue
            if horizon_row.count < 2:
                category_status.append(
                    (category.name, f"{policy_name}:fewer_than_two_casualties")
                )
                eligible = False
            value = horizon_row.gini
            if value is None:
                category_status.append((category.name, f"{policy_name}:missing_metric"))
                eligible = False
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not is_finite_number(value)
            ):
                category_status.append((category.name, f"{policy_name}:invalid_metric"))
                eligible = False
                continue
            if not 0.0 <= float(value) <= 1.0:
                category_status.append((category.name, f"{policy_name}:invalid_metric"))
                eligible = False
                continue
            category_status.append((category.name, f"{policy_name}:eligible"))

    if eligible:
        return AtomicMacroEligibility(True, "eligible", tuple(category_status))
    return AtomicMacroEligibility(
        False, "atomic_eligibility_failed", tuple(category_status)
    )


def classify_macro_pairs(
    records: Iterable[RunRecord],
    spec_name: str,
    fair_wait: str,
    greedy: str,
    *,
    expected_seeds: Iterable[int] | None = None,
) -> tuple[MacroPairClassification, ...]:
    """Classify every observed or manifested macro pair exactly once.

    This is the authoritative grouping and atomic eligibility implementation
    shared by macro differences, coverage, and end-to-end summaries.
    """
    kept = tuple(records)
    if fair_wait == greedy:
        raise ValueError("compare two different policies")

    expected: tuple[int, ...] | None = None
    seen_expected: set[int] = set()
    if expected_seeds is not None:
        expected = tuple(expected_seeds)
        for seed in expected:
            if isinstance(seed, bool) or not isinstance(seed, int):
                raise ValueError("expected seeds must be integers")
            if seed < 0:
                raise ValueError("expected seeds cannot be negative")
            if seed in seen_expected:
                raise ValueError(f"duplicate expected seed {seed}")
            seen_expected.add(seed)

    by_seed: dict[int, dict[str, RunRecord]] = {}
    for record in kept:
        if record.policy_name not in (fair_wait, greedy):
            continue
        slot = by_seed.setdefault(record.seed, {})
        if record.policy_name in slot:
            raise ValueError(
                f"seed {record.seed} has two records for policy {record.policy_name!r}"
            )
        slot[record.policy_name] = record

    for seed in by_seed:
        if expected is not None and seed not in seen_expected:
            raise ValueError(
                f"observed seed {seed} is outside the expected seed manifest"
            )

    seed_manifest = sorted(seen_expected) if expected is not None else sorted(by_seed)
    classifications: list[MacroPairClassification] = []
    for seed in seed_manifest:
        slot = by_seed.get(seed, {})
        fair_wait_record = slot.get(fair_wait)
        greedy_record = slot.get(greedy)
        if fair_wait_record is None or greedy_record is None:
            classifications.append(
                MacroPairClassification(
                    seed,
                    AtomicMacroEligibility(False, "missing_policy_record", ()),
                    None,
                )
            )
            continue
        if (
            fair_wait_record.spec_name != spec_name
            or greedy_record.spec_name != spec_name
        ):
            classifications.append(
                MacroPairClassification(
                    seed,
                    AtomicMacroEligibility(False, "pair_spec_name_mismatch", ()),
                    None,
                )
            )
            continue
        eligibility = atomic_macro_eligibility(fair_wait_record, greedy_record)
        if not eligibility.eligible:
            classifications.append(MacroPairClassification(seed, eligibility, None))
            continue
        difference = macro_horizon_gini_pair_difference(
            fair_wait_record,
            greedy_record,
        )
        if difference is None:
            classifications.append(
                MacroPairClassification(
                    seed,
                    AtomicMacroEligibility(False, "invalid_macro_difference", ()),
                    None,
                )
            )
            continue
        classifications.append(
            MacroPairClassification(
                seed,
                eligibility,
                difference,
            )
        )
    return tuple(classifications)


def macro_paired_differences(
    records: Iterable[RunRecord],
    spec_name: str,
    fair_wait: str,
    greedy: str,
) -> tuple[list[float], list[AtomicMacroEligibility]]:
    """Backward-compatible view of shared atomic macro classification."""
    classifications = classify_macro_pairs(records, spec_name, fair_wait, greedy)
    differences = [
        item.difference
        for item in classifications
        if item.eligibility.eligible and item.difference is not None
    ]
    exclusions = [
        item.eligibility for item in classifications if not item.eligibility.eligible
    ]
    return differences, exclusions


def paired_differences(
    records: Iterable[RunRecord],
    spec_name: str,
    first: str,
    second: str,
    metric: Metric,
) -> list[float]:
    """``metric`` of ``first`` minus ``metric`` of ``second``, one per seed.

    Like ``paired_values``, but a seed where either metric is None is left
    out. ``uncertainty.pair_coverage`` counts what was left out. Non-finite
    metric values raise ValueError and overflowed differences raise
    OverflowError.
    """
    pairs = paired_values(records, spec_name, first, second, metric)
    differences: list[float] = []
    for first_value, second_value in pairs:
        if first_value is None or second_value is None:
            continue
        left = _require_finite_real(first_value, "paired metric")
        right = _require_finite_real(second_value, "paired metric")
        diff = left - right
        if not is_finite_number(diff):
            raise OverflowError("paired difference exceeded finite float range")
        differences.append(diff)
    return differences


def finite_paired_differences(
    records: Iterable[RunRecord],
    spec_name: str,
    first: str,
    second: str,
    measure: Metric,
) -> list[float] | None:
    """Finite paired differences for complete seed pairs, or None on invalid/overflow.

    Unlike ``paired_differences``, missing policy records on one side do not
    raise; only complete pairs (both policies present for a seed) are paired.
    If any non-None pair has a non-finite value or its difference overflows,
    returns None rather than silently dropping that observation.
    """
    by_seed: dict[int, dict[str, RunRecord]] = {}
    for record in records:
        if record.spec_name != spec_name:
            continue
        if record.policy_name not in (first, second):
            continue
        slot = by_seed.setdefault(record.seed, {})
        if record.policy_name in slot:
            raise ValueError(
                f"seed {record.seed} has two records for policy {record.policy_name!r}"
            )
        slot[record.policy_name] = record

    complete: list[RunRecord] = []
    for seed in sorted(by_seed):
        slot = by_seed[seed]
        if first in slot and second in slot:
            if slot[first].spec_hash != slot[second].spec_hash:
                raise ValueError(f"seed {slot[first].seed} was run on different specs")
            complete.extend((slot[first], slot[second]))

    differences: list[float] = []
    for record_pair in zip(complete[::2], complete[1::2], strict=True):
        first_record, second_record = record_pair
        try:
            first_value = measure(first_record)
            second_value = measure(second_record)
        except OverflowError:
            return None
        if first_value is None or second_value is None:
            continue
        if (
            isinstance(first_value, bool)
            or isinstance(second_value, bool)
            or not isinstance(first_value, (int, float))
            or not isinstance(second_value, (int, float))
        ):
            raise ValueError("paired metric values must be numeric or None")
        if not is_finite_number(first_value) or not is_finite_number(second_value):
            return None
        difference = float(first_value) - float(second_value)
        if not is_finite_number(difference):
            return None
        differences.append(difference)
    return differences
