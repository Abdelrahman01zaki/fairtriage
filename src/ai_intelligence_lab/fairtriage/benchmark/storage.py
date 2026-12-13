"""Save RunRecords as JSON lines and read them back.

One record per line, so a long experiment can be inspected, appended to or
streamed. A line written before a field existed reads back with that field's
default, which is why every later field of RunRecord must have one.
"""

import json
import math
from collections.abc import Iterable
from io import BytesIO, TextIOWrapper
from pathlib import Path
from typing import Any, NoReturn

from ai_intelligence_lab.fairtriage.benchmark.records import (
    RunRecord,
    generation_manifest_json,
    to_json_dict,
)
from ai_intelligence_lab.fairtriage.domain.triage import TriageCategory
from ai_intelligence_lab.fairtriage.fairness.metrics import (
    CategoryFairness,
    HorizonWaits,
)


def _reject_json_constant(token: str) -> NoReturn:
    raise ValueError(f"non-standard JSON constant {token!r}")


def _parse_finite_json_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON float")
    return value


def _parse_category(item: Any) -> TriageCategory:
    if not isinstance(item, dict):
        raise TypeError("category entry must be a JSON object")
    name = item["category"]
    if not isinstance(name, str):
        raise TypeError("category name must be a string")
    return TriageCategory[name]


def _require_rows(raw: object, field: str) -> list[Any]:
    if not isinstance(raw, list):
        raise TypeError(f"{field} must be a JSON array")
    return raw


def from_json_dict(row: dict[str, Any]) -> RunRecord:
    """The inverse of ``to_json_dict``; missing optional fields take defaults."""
    if not isinstance(row, dict):
        raise TypeError("record row must be a JSON object")
    raw_categories = _require_rows(row["categories"], "categories")
    categories = tuple(
        CategoryFairness(
            _parse_category(item),
            item["transported"],
            item["unserved"],
            item["mean_wait"],
            item["median_wait"],
            item["worst_wait"],
            item["gini"],
            item.get("mean_to_hospital"),
            item.get("worst_to_hospital"),
        )
        for item in raw_categories
    )
    raw_horizon_waits = _require_rows(row.get("horizon_waits", []), "horizon_waits")
    horizon_waits = tuple(
        HorizonWaits(
            _parse_category(item),
            item["count"],
            item["mean_wait"],
            item["gini"],
        )
        for item in raw_horizon_waits
    )
    horizon = row.get("horizon", 0.0)
    return RunRecord(
        row["schema_version"],
        row["spec_name"],
        row["spec_hash"],
        row["seed"],
        row["policy_name"],
        row["served"],
        row["unserved_total"],
        row["end_time"],
        categories,
        horizon_waits,
        horizon,
    )


def write_records(path: Path, records: Iterable[RunRecord]) -> int:
    """Write one JSON line per record to a new file; return how many were written.

    An existing file is never overwritten: it raises FileExistsError.
    """
    count = 0
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        for record in records:
            line = json.dumps(to_json_dict(record), sort_keys=True, allow_nan=False)
            handle.write(line + "\n")
            count += 1
    return count


def write_generation_manifest(path: Path, manifest: dict[str, object]) -> None:
    """Write one canonical generation-manifest JSON object without overwriting."""
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(generation_manifest_json(manifest) + "\n")


def _read_record_lines(lines: Iterable[str], source: str) -> tuple[RunRecord, ...]:
    """Shared JSONL parser for path-backed and in-memory record inputs."""
    records: list[RunRecord] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            loaded = json.loads(
                line,
                parse_constant=_reject_json_constant,
                parse_float=_parse_finite_json_float,
            )
            records.append(from_json_dict(loaded))
        except (KeyError, ValueError, TypeError) as error:
            raise ValueError(f"{source}: line {number}: {error!r}") from error
    return tuple(records)


def read_records(path: Path) -> tuple[RunRecord, ...]:
    """Every record in ``path``. A bad line raises ValueError naming its number."""
    with path.open(encoding="utf-8") as handle:
        return _read_record_lines(handle, str(path))


def read_records_bytes(
    data: bytes,
    *,
    source: str = "<memory>",
) -> tuple[RunRecord, ...]:
    """Parse one immutable UTF-8 JSONL byte snapshot using the shared reader."""
    if not isinstance(data, bytes):
        raise TypeError("record data must be bytes")
    with TextIOWrapper(BytesIO(data), encoding="utf-8") as handle:
        return _read_record_lines(handle, source)
