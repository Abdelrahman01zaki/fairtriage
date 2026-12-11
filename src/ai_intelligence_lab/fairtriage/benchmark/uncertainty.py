"""What a mean difference hides: where the per-seed differences lie, and how
many seeds were left out.

Both functions only read records. They change no metric and write nothing.
"""

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from ai_intelligence_lab.core.numeric import is_finite_number
from ai_intelligence_lab.fairtriage.benchmark.comparison import (
    AtomicMacroEligibility,
    MacroPairClassification,
    Metric,
    classify_macro_pairs,
)
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord
from ai_intelligence_lab.fairtriage.benchmark.stats import PairedSummary, paired_summary


def _require_strict_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    return value


def _require_finite_real(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be finite")
    if not is_finite_number(value):
        raise ValueError(f"{name} must be finite")
    return float(value)


@dataclass(frozen=True, slots=True)
class Spread:
    """Median, 5% and 95% quantiles and range of one set of values.

    The quantiles interpolate linearly between the two nearest data points,
    with the smallest value as 0% and the largest as 100%.
    """

    n: int
    median: float
    q05: float
    q95: float
    minimum: float
    maximum: float

    def __post_init__(self) -> None:
        count = _require_strict_int(self.n, "n")
        if count < 1:
            raise ValueError("n must be at least 1")
        median = _require_finite_real(self.median, "median")
        q05 = _require_finite_real(self.q05, "q05")
        q95 = _require_finite_real(self.q95, "q95")
        minimum = _require_finite_real(self.minimum, "minimum")
        maximum = _require_finite_real(self.maximum, "maximum")
        if not minimum <= q05 <= q95 <= maximum:
            raise ValueError("spread quantiles must lie within [minimum, maximum]")
        if not minimum <= median <= maximum:
            raise ValueError("median must lie within [minimum, maximum]")


def spread(values: Sequence[float]) -> Spread:
    """Describe ``values``, for example the differences of two policies."""
    if not values:
        raise ValueError("spread needs at least one value")
    ordered = sorted(_require_finite_real(value, "values") for value in values)
    count = len(ordered)
    mid = count // 2
    median = ordered[mid] if count % 2 else ordered[mid - 1] / 2.0 + ordered[mid] / 2.0

    if count == 1:
        # statistics.quantiles refuses a single point before Python 3.13.
        low = high = ordered[0]
    else:
        scale = max(abs(ordered[0]), abs(ordered[-1]))
        if scale == 0.0:
            low = high = 0.0
        else:
            scaled = [value / scale for value in ordered]
            cuts = statistics.quantiles(scaled, n=20, method="inclusive")
            low = max(ordered[0], min(ordered[-1], cuts[0] * scale))
            high = max(ordered[0], min(ordered[-1], cuts[-1] * scale))
            if low > high:
                low = high
    return Spread(
        count,
        median,
        low,
        high,
        ordered[0],
        ordered[-1],
    )


@dataclass(frozen=True, slots=True)
class PairCoverage:
    """How many seeds gave a difference, and why the others did not.

    The five original fields remain the backward-compatible view of observed
    policy pairs and metric values: ``seeds`` and ``used`` count the records
    seen, while the three missing fields classify ``None`` metric values.

    Additional fields provide an explicit experiment manifest and separate
    record availability, metric missingness, and non-finite metric values.

    ``used`` means both metric values are present, regardless of finiteness.
    Missingness fields and invalid-side diagnostics may overlap: for example,
    ``None`` plus infinity is first-metric missing and second-metric invalid.
    """

    seeds: int
    used: int
    missing_first_only: int
    missing_second_only: int
    missing_both: int

    expected_pairs: int | None = field(default=None, compare=False, repr=False)
    complete_record_pairs: int = field(default=0, compare=False, repr=False)
    valid_metric_pairs: int = field(default=0, compare=False, repr=False)

    missing_record_first: int = field(default=0, compare=False, repr=False)
    missing_record_second: int = field(default=0, compare=False, repr=False)
    missing_record_both: int = field(default=0, compare=False, repr=False)

    missing_metric_both: int = field(default=0, compare=False, repr=False)
    missing_metric_first: int = field(default=0, compare=False, repr=False)
    missing_metric_second: int = field(default=0, compare=False, repr=False)

    invalid_metric_first: int = field(default=0, compare=False, repr=False)
    invalid_metric_second: int = field(default=0, compare=False, repr=False)
    invalid_metric_both: int = field(default=0, compare=False, repr=False)
    valid_metric_both: int = field(default=0, compare=False, repr=False)

    invalid_metric_pairs: int = field(default=0, compare=False, repr=False)
    invalid_complete_metric_pairs: int = field(default=0, compare=False, repr=False)
    record_pair_coverage: float | None = field(default=None, compare=False, repr=False)
    valid_pair_coverage: float | None = field(default=None, compare=False, repr=False)
    metric_validity_given_complete_records: float | None = field(
        default=None, compare=False, repr=False
    )


@dataclass(frozen=True, slots=True)
class MacroHorizonGiniCoverage:
    """Atomic macro-pair coverage and explicit exclusion reasons."""

    expected_pairs: int
    eligible_pairs: int
    excluded_pairs: int
    missing_record_pairs: int
    missing_category_pairs: int
    missing_metric_pairs: int
    invalid_metric_pairs: int
    fewer_than_two_pairs: int
    pair_identity_mismatch_pairs: int
    reasons: tuple[tuple[int, str], ...]

    def eligibility_ratio(self) -> float | None:
        if self.expected_pairs == 0:
            return None
        return self.eligible_pairs / self.expected_pairs


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return numerator / denominator


def _is_invalid_metric_value(value: float | None) -> bool:
    if value is None:
        return False
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("metric values must be numeric or None")
    return not is_finite_number(value)


def _safe_metric_value(record: RunRecord, metric: Metric) -> float | None:
    """Call a metric while preserving overflow as an invalid metric value."""
    try:
        return metric(record)
    except OverflowError:
        return float("inf")


def pair_coverage(
    records: Iterable[RunRecord],
    spec_name: str,
    first: str,
    second: str,
    metric: Metric,
    *,
    expected_seeds: Iterable[int] | None = None,
) -> PairCoverage:
    """Classify paired seeds, metric missingness, and invalid metric values.

    ``paired_values`` and ``paired_differences`` keep their existing strict
    behavior. This function additionally accepts an explicit experiment seed
    manifest. When no manifest is supplied, no denominator or coverage ratio
    is invented.

    Missingness describes ``None`` values. Invalid-side fields describe
    non-finite values independently and may overlap missingness. Finite zero
    and negative values are valid; finite values are the metric's only
    requirement here.
    """
    if first == second:
        raise ValueError("compare two different policies")

    kept = tuple(records)

    by_seed: dict[int, dict[str, RunRecord]] = {}
    for record in kept:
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

    for seed, slot in by_seed.items():
        if (
            first in slot
            and second in slot
            and slot[first].spec_hash != slot[second].spec_hash
        ):
            raise ValueError(f"seed {seed} was run on different specs")

    if expected_seeds is None:
        pairs: list[tuple[float | None, float | None]] = []
        for seed in sorted(by_seed):
            slot = by_seed[seed]
            if len(slot) != 2:
                raise ValueError(f"seed {seed} was not run under both policies")
            if slot[first].spec_hash != slot[second].spec_hash:
                raise ValueError(f"seed {seed} was run on different specs")
            pairs.append(
                (
                    _safe_metric_value(slot[first], metric),
                    _safe_metric_value(slot[second], metric),
                )
            )
        complete = len(pairs)
        used = sum(a is not None and b is not None for a, b in pairs)
        missing_first = sum(a is None and b is not None for a, b in pairs)
        missing_second = sum(a is not None and b is None for a, b in pairs)
        missing_both = sum(a is None and b is None for a, b in pairs)

        valid = 0
        invalid_first = 0
        invalid_second = 0
        invalid_both = 0
        invalid_complete = 0
        for first_value, second_value in pairs:
            first_invalid = _is_invalid_metric_value(first_value)
            second_invalid = _is_invalid_metric_value(second_value)
            invalid_first += bool(first_invalid)
            invalid_second += bool(second_invalid)
            if first_invalid and second_invalid:
                invalid_both += 1
            if first_value is not None and second_value is not None:
                if first_invalid or second_invalid:
                    invalid_complete += 1
                else:
                    valid += 1

        invalid_pairs = invalid_first + invalid_second - invalid_both

        return PairCoverage(
            seeds=len(pairs),
            used=used,
            missing_first_only=missing_first,
            missing_second_only=missing_second,
            missing_both=missing_both,
            complete_record_pairs=complete,
            valid_metric_pairs=valid,
            invalid_metric_pairs=invalid_pairs,
            invalid_complete_metric_pairs=invalid_complete,
            invalid_metric_first=invalid_first,
            invalid_metric_second=invalid_second,
            invalid_metric_both=invalid_both,
            valid_metric_both=valid,
            missing_metric_both=missing_both,
            missing_metric_first=missing_first,
            missing_metric_second=missing_second,
        )

    expected = tuple(expected_seeds)
    seen_expected: set[int] = set()
    for seed in expected:
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("expected seeds must be integers")
        if seed < 0:
            raise ValueError("expected seeds cannot be negative")
        if seed in seen_expected:
            raise ValueError(f"duplicate expected seed {seed}")
        seen_expected.add(seed)

    for seed in by_seed:
        if seed not in seen_expected:
            raise ValueError(
                f"observed seed {seed} is outside the expected seed manifest"
            )

    missing_record_first = 0
    missing_record_second = 0
    missing_record_both = 0
    missing_metric_both = 0
    missing_metric_first = 0
    missing_metric_second = 0
    invalid_metric_first = 0
    invalid_metric_second = 0
    invalid_metric_both = 0
    valid_metric_both = 0

    complete_record_pairs = 0
    valid_metric_pairs = 0
    invalid_complete_metric_pairs = 0
    used = 0

    for seed in sorted(seen_expected):
        slot = by_seed.get(seed, {})
        if first not in slot and second not in slot:
            missing_record_both += 1
            continue
        if first not in slot:
            missing_record_first += 1
            continue
        if second not in slot:
            missing_record_second += 1
            continue

        complete_record_pairs += 1
        first_value = _safe_metric_value(slot[first], metric)
        second_value = _safe_metric_value(slot[second], metric)

        if first_value is None and second_value is None:
            missing_metric_both += 1
        elif first_value is None:
            missing_metric_first += 1
            if _is_invalid_metric_value(second_value):
                invalid_metric_second += 1
        elif second_value is None:
            missing_metric_second += 1
            if _is_invalid_metric_value(first_value):
                invalid_metric_first += 1
        else:
            used += 1
            first_invalid = _is_invalid_metric_value(first_value)
            second_invalid = _is_invalid_metric_value(second_value)
            invalid_metric_first += bool(first_invalid)
            invalid_metric_second += bool(second_invalid)
            if first_invalid and second_invalid:
                invalid_metric_both += 1
            if first_invalid or second_invalid:
                invalid_complete_metric_pairs += 1
            else:
                valid_metric_both += 1
                valid_metric_pairs += 1

    expected_pairs = len(seen_expected)
    invalid_metric_pairs = (
        invalid_metric_first + invalid_metric_second - invalid_metric_both
    )
    missing_first = missing_metric_first
    missing_second = missing_metric_second
    missing_both = missing_metric_both

    return PairCoverage(
        seeds=complete_record_pairs,
        used=used,
        missing_first_only=missing_first,
        missing_second_only=missing_second,
        missing_both=missing_both,
        expected_pairs=expected_pairs,
        complete_record_pairs=complete_record_pairs,
        valid_metric_pairs=valid_metric_pairs,
        missing_record_first=missing_record_first,
        missing_record_second=missing_record_second,
        missing_record_both=missing_record_both,
        missing_metric_both=missing_metric_both,
        missing_metric_first=missing_metric_first,
        missing_metric_second=missing_metric_second,
        invalid_metric_first=invalid_metric_first,
        invalid_metric_second=invalid_metric_second,
        invalid_metric_both=invalid_metric_both,
        valid_metric_both=valid_metric_both,
        invalid_metric_pairs=invalid_metric_pairs,
        invalid_complete_metric_pairs=invalid_complete_metric_pairs,
        record_pair_coverage=_ratio(complete_record_pairs, expected_pairs),
        valid_pair_coverage=_ratio(valid_metric_pairs, expected_pairs),
        metric_validity_given_complete_records=_ratio(
            valid_metric_pairs, complete_record_pairs
        ),
    )


def _macro_horizon_gini_pair_coverage_from_classifications(
    classifications: tuple[MacroPairClassification, ...],
    expected_pairs: int,
) -> MacroHorizonGiniCoverage:
    """Build coverage from exactly one authoritative classification result."""
    eligible_pairs = 0
    missing_record_pairs = 0
    missing_category_pairs = 0
    missing_metric_pairs = 0
    invalid_metric_pairs = 0
    fewer_than_two_pairs = 0
    identity_mismatch_pairs = 0
    reasons: list[tuple[int, str]] = []

    for classification in classifications:
        seed = classification.seed
        eligibility: AtomicMacroEligibility = classification.eligibility
        if eligibility.eligible:
            eligible_pairs += 1
            continue

        reason = eligibility.reason
        if reason == "missing_policy_record":
            missing_record_pairs += 1
        elif reason in (
            "pair_spec_name_mismatch",
            "pair_seed_mismatch",
            "pair_spec_hash_mismatch",
        ):
            identity_mismatch_pairs += 1
        else:
            category_reasons = tuple(reason for _, reason in eligibility.categories)
            if any("missing_category" in item for item in category_reasons):
                missing_category_pairs += 1
            if any("missing_metric" in item for item in category_reasons):
                missing_metric_pairs += 1
            if any("invalid_metric" in item for item in category_reasons):
                invalid_metric_pairs += 1
            if any("fewer_than_two_casualties" in item for item in category_reasons):
                fewer_than_two_pairs += 1
        reasons.append((seed, reason))

    excluded_pairs = sum(
        not classification.eligibility.eligible
        for classification in classifications
    )
    if len(classifications) != expected_pairs:
        raise ValueError("macro coverage classification count does not match expected pairs")
    seeds = tuple(classification.seed for classification in classifications)
    if len(seeds) != len(set(seeds)):
        raise ValueError("macro coverage classified a manifest seed more than once")
    if len(reasons) != excluded_pairs:
        raise ValueError("macro coverage has an unclassified excluded pair")
    if eligible_pairs + excluded_pairs != expected_pairs:
        raise ValueError("macro coverage pair accounting does not reconcile")
    return MacroHorizonGiniCoverage(
        expected_pairs=expected_pairs,
        eligible_pairs=eligible_pairs,
        excluded_pairs=excluded_pairs,
        missing_record_pairs=missing_record_pairs,
        missing_category_pairs=missing_category_pairs,
        missing_metric_pairs=missing_metric_pairs,
        invalid_metric_pairs=invalid_metric_pairs,
        fewer_than_two_pairs=fewer_than_two_pairs,
        pair_identity_mismatch_pairs=identity_mismatch_pairs,
        reasons=tuple(reasons),
    )


def macro_horizon_gini_pair_coverage(
    records: Iterable[RunRecord],
    spec_name: str,
    fair_wait: str,
    greedy: str,
    *,
    expected_seeds: Iterable[int],
) -> MacroHorizonGiniCoverage:
    """Public macro coverage built by the authoritative shared classifier."""
    planned = tuple(expected_seeds)
    classifications = classify_macro_pairs(
        records,
        spec_name,
        fair_wait,
        greedy,
        expected_seeds=planned,
    )
    return _macro_horizon_gini_pair_coverage_from_classifications(
        classifications,
        len(planned),
    )


@dataclass(frozen=True, slots=True)
class MacroHorizonGiniSummary:
    """Complete macro horizon-Gini analysis from shared atomic classification."""

    differences: tuple[float, ...]
    summary: PairedSummary | None
    coverage: MacroHorizonGiniCoverage
    exclusions: tuple[AtomicMacroEligibility, ...]


def summarize_macro_horizon_gini(
    records: Iterable[RunRecord],
    spec_name: str,
    fair_wait: str,
    greedy: str,
    *,
    expected_seeds: Iterable[int],
    min_pairs: int = 100,
) -> MacroHorizonGiniSummary:
    """Classify atomically, then summarize only eligible macro differences."""
    if isinstance(min_pairs, bool) or not isinstance(min_pairs, int) or min_pairs < 1:
        raise ValueError("min_pairs must be an integer of at least 1")

    kept = tuple(records)
    planned = tuple(expected_seeds)
    classifications = classify_macro_pairs(
        kept,
        spec_name,
        fair_wait,
        greedy,
        expected_seeds=planned,
    )
    differences = tuple(
        item.difference
        for item in classifications
        if item.eligibility.eligible and item.difference is not None
    )
    exclusions = tuple(
        item.eligibility
        for item in classifications
        if not item.eligibility.eligible
    )
    coverage = _macro_horizon_gini_pair_coverage_from_classifications(
        classifications,
        len(planned),
    )

    if len(differences) < min_pairs:
        summary = None
    else:
        summary = paired_summary(differences, min_pairs=min_pairs)
    return MacroHorizonGiniSummary(differences, summary, coverage, exclusions)
