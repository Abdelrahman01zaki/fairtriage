import threading
import urllib.request

import pytest

from ai_intelligence_lab.workbench.api import route
from ai_intelligence_lab.workbench.server import HOST, make_server

PRESETS = [
    ("plain", "b1_a2_w0", 36, "greedy", "greedy_fifo"),
    ("plain", "b4_a2_w0", 40, "greedy", "greedy_fifo"),
    ("specialty", "b3_a2_w240", 131, "greedy", "optimal"),
]


@pytest.fixture
def server():
    running = make_server(0)
    thread = threading.Thread(target=running.serve_forever, daemon=True)
    thread.start()
    yield running
    running.shutdown()
    running.server_close()
    thread.join()


def test_the_demo_page_is_served_with_the_simulation_notice(server):
    url = f"http://{HOST}:{server.server_address[1]}/demo"
    with urllib.request.urlopen(url, timeout=10) as reply:
        status = reply.status
        content_type = reply.headers["Content-Type"]
        policy = reply.headers["Content-Security-Policy"]
        body = reply.read().decode()

    assert status == 200
    assert content_type.startswith("text/html")
    assert "default-src 'none'" in policy
    assert "Illustrative simulated data, not a real incident." in body
    for _, cell, *_ in PRESETS:
        assert cell in body


@pytest.mark.parametrize(("grid", "cell", "seed", "first", "second"), PRESETS)
def test_every_demo_preset_is_answered_by_the_api(grid, cell, seed, first, second):
    base = f"grid={grid}&cell={cell}&seed={seed}"

    assert route(f"/api/scenario?{base}")[0] == 200
    for policy in (first, second):
        assert route(f"/api/simulate?{base}&policy={policy}")[0] == 200
