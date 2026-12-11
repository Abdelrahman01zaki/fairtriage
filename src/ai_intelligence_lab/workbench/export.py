"""One run as a CSV table, one row per casualty.

Every value is read from the replies of ``api.route``, so the same checks apply
and the table shows what the other routes show. Numbers are not rounded.
"""

import csv
import io
import json
from typing import Any

from ai_intelligence_lab.workbench.api import route

COLUMNS = (
    "casualty_id",
    "category",
    "reported_at",
    "needs",
    "hospital_id",
    "ambulance_id",
    "waited",
    "delivered_at",
    "policy",
    "stay_minutes",
    "sha256",
)

Download = tuple[int, str, bytes, str | None]


def export_csv(target: str) -> Download:
    """The CSV of the run named by the query of ``target``, or the JSON error."""
    query = target.partition("?")[2]
    status, run = route("/api/simulate?" + query)
    if status != 200:
        return _refused(status, run)
    status, scene = route("/api/scenario?" + query)
    if status != 200:
        return _refused(status, scene)

    sent = {item["casualty_id"]: item for item in run["result"]["transports"]}
    out = io.StringIO()
    if "excel=1" in query.split("&"):
        out.write("sep=,\n")
    table = csv.writer(out, lineterminator="\n")
    table.writerow(COLUMNS)
    for casualty in scene["scenario"]["casualties"]:
        trip = sent.get(casualty["id"], {})
        row = (
            casualty["id"],
            casualty["category"],
            casualty["reported_at"],
            ";".join(casualty["needs"]),
            trip.get("hospital_id"),
            trip.get("ambulance_id"),
            trip.get("waited"),
            trip.get("delivered_at"),
            run["policy"],
            run.get("stay_minutes"),
            run["sha256"],
        )
        table.writerow(row)
    name = f"{run['grid']}_{run['cell']}_seed{run['seed']}_{run['sha256'][:8]}.csv"
    return 200, "text/csv; charset=utf-8", out.getvalue().encode("utf-8"), name


def _refused(status: int, data: dict[str, Any]) -> Download:
    body = json.dumps(data, allow_nan=False).encode("utf-8")
    return status, "application/json; charset=utf-8", body, None
