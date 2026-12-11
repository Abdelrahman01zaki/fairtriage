"""Small helpers for finite numeric validation."""

import math


def is_finite_number(value: object) -> bool:
    """Whether ``value`` is a real number representable as a finite float.

    Python integers are unbounded, while ``math.isfinite`` converts them to a
    float and can raise ``OverflowError``. Booleans are explicitly rejected.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False
