"""Pair the records of two policies by seed and take one difference per seed.

Both policies ran on the same scenario for each seed, so the difference of a
metric on that seed is a paired difference. The list it returns is what
``paired_summary`` takes.
"""

import math
from collections.abc import Callable, Iterable

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory

Metric = Callable[[RunRecord], float | None]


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
METRIC_NAMES = (DEFAULT_METRIC, "red_wait", "black_wait", "total_wait")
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
