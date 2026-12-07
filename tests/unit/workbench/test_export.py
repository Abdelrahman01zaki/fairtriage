import csv
import io
import threading
import urllib.request

from ai_intelligence_lab.workbench.export import export_csv
from ai_intelligence_lab.workbench.server import make_server

QUERY = "grid=specialty&cell=b3_a2_w240&seed=131&policy=optimal"


def _rows(body):
    return list(csv.DictReader(io.StringIO(body.decode("utf-8"))))


def test_one_row_per_casualty_with_blanks_for_the_unserved():
    status, content_type, body, name = export_csv("/api/export.csv?" + QUERY)

    rows = _rows(body)
    unserved = {r["casualty_id"] for r in rows if not r["hospital_id"]}
    assert status == 200
    assert content_type.startswith("text/csv")
    assert name is not None and name.endswith(".csv")
    assert len(rows) == 12
    assert unserved == {"C1", "C6", "C8"}


def test_the_table_names_the_run_it_came_from():
    _, _, body, _ = export_csv("/api/export.csv?" + QUERY + "&stay_minutes=120")

    rows = _rows(body)
    assert all(r["sha256"].startswith("de5be376") for r in rows)
    assert all(r["hospital_id"] for r in rows)


def test_a_bad_request_gives_no_file():
    status, _, _, name = export_csv("/api/export.csv?grid=nope")

    assert status == 400
    assert name is None


def test_the_server_sends_the_table_as_a_download():
    server = make_server(0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/api/export.csv?{QUERY}"
        with urllib.request.urlopen(url) as reply:
            disposition = reply.headers["Content-Disposition"]
    finally:
        server.shutdown()
        server.server_close()

    assert disposition.startswith("attachment; filename=")


def test_the_excel_variant_only_adds_a_separator_hint():
    _, _, plain, _ = export_csv("/api/export.csv?" + QUERY)
    _, _, excel, _ = export_csv("/api/export.csv?" + QUERY + "&excel=1")

    assert excel == b"sep=,\n" + plain
