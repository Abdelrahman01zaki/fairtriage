from ai_intelligence_lab.workbench.api import route

QUERY = "grid=specialty&cell=b3_a2_w240&seed=131&policy=optimal"


def test_trace_route_gives_one_step_per_transport():
    status, trace = route("/api/trace?" + QUERY)
    _, run = route("/api/simulate?" + QUERY)

    assert status == 200
    sent = [t["casualty_id"] for t in run["result"]["transports"]]
    assert [s["casualty_id"] for s in trace["steps"]] == sent


def test_trace_route_shows_what_was_known_at_a_dispatch():
    _, trace = route("/api/trace?" + QUERY)

    step = next(s for s in trace["steps"] if s["casualty_id"] == "C7")
    assert step["hospital_id"] == "H1"
    assert step["waiting"] == ["C7", "C5"]
    assert {"hospital_id": "H2", "beds": 1} in step["free_beds"]
    assert {"casualty_id": "C5", "hospital_id": "H2"} in step["planned"]


def test_trace_route_rejects_an_unknown_policy():
    status, _ = route("/api/trace?grid=plain&cell=b1_a2_w0&seed=1&policy=nope")

    assert status == 400
