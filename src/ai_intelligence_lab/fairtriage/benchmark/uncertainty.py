"""What a mean difference hides: where the per-seed differences lie, and how
many seeds were left out.

Both functions only read records. They change no metric and write nothing.
"""

import math
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ai_intelligence_lab.fairtriage.benchmark.comparison import Metric, paired_values
from ai_intelligence_lab.fairtriage.benchmark.records import RunRecord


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


def spread(values: Sequence[float]) -> Spread:
    """Describe ``values``, for example the differences of two policies."""
    if not values:
        raise ValueError("spread needs at least one value")
    if any(not math.isfinite(value) for value in values):
        raise ValueError("values must be finite")
    ordered = sorted(values)
    if len(ordered) == 1:
        # statistics.quantiles refuses a single point before Python 3.13.
        low = high = ordered[0]
    else:
        cuts = statistics.quantiles(ordered, n=20, method="inclusive")
        low, high = cuts[0], cuts[-1]
    return Spread(
        len(ordered),
        statistics.median(ordered),
        low,
        high,
        ordered[0],
        ordered[-1],
    )


@dataclass(frozen=True, slots=True)
class PairCoverage:
    """How many seeds gave a difference, and why the others did not."""

    seeds: int
    used: int
    missing_first_only: int
    missing_second_only: int
    missing_both: int


def pair_coverage(
    records: Iterable[RunRecord],
    spec_name: str,
    first: str,
    second: str,
    metric: Metric,
) -> PairCoverage:
    """Count the seeds that ``paired_differences`` keeps and leaves out."""
    pairs = paired_values(records, spec_name, first, second, metric)
    return PairCoverage(
        len(pairs),
        sum(a is not None and b is not None for a, b in pairs),
        sum(a is None and b is not None for a, b in pairs),
        sum(a is not None and b is None for a, b in pairs),
        sum(a is None and b is None for a, b in pairs),
    )
