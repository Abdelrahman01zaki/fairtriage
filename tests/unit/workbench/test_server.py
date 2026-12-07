import json
import threading
import urllib.error
import urllib.request

import pytest

from ai_intelligence_lab.workbench.api import route
from ai_intelligence_lab.workbench.server import HOST, make_server

SIMULATE = "/api/simulate?grid=specialty&cell=b3_a2_w240&seed=131&policy=optimal"


@pytest.fixture
def server():
    running = make_server(0)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield running
    running.shutdown()
    running.server_close()
    thread.join()


def _get(server, target, data=None):
    url = f"http://{HOST}:{server.server_address[1]}{target}"
    try:
        with urllib.request.urlopen(url, data=data, timeout=10) as reply:
            return reply.status, reply.headers, reply.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def test_the_server_listens_on_the_loopback_address_only(server):
    assert server.server_address[0] == "127.0.0.1"


def test_the_page_is_served_with_the_simulation_notice(server):
    status, headers, body = _get(server, "/")

    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "Illustrative simulated data, not a real incident." in body.decode()


def test_the_grid_summary_is_served_as_json(server):
    status, headers, body = _get(server, "/api/grid")

    assert status == 200
    assert headers["Content-Type"].startswith("application/json")
    assert json.loads(body) == route("/api/grid")[1]


def test_a_simulation_over_http_equals_the_route(server):
    status, _, body = _get(server, SIMULATE)

    assert status == 200
    assert json.loads(body) == route(SIMULATE)[1]


def test_a_bad_request_keeps_its_status(server):
    status, _, body = _get(server, "/api/scenario?grid=plain&cell=../x&seed=1")

    assert status == 400
    assert "error" in json.loads(body)


@pytest.mark.parametrize(
    "target",
    ["/server.py", "/static/index.html", "/../../pyproject.toml", "/..%2f..%2fx"],
)
def test_nothing_but_the_page_and_the_api_is_served(server, target):
    status, _, _ = _get(server, target)

    assert status == 404


def test_only_get_is_answered(server):
    status, _, _ = _get(server, "/api/grid", data=b"{}")

    assert status == 501
