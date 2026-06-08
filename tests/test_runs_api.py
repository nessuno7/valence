import pytest

GRAPH_PAYLOAD = {
    "name": "run test graph",
    "nodes": {
        "t1":   {"id": "t1",   "type": "v1_trigger_1"},
        "sink": {"id": "sink", "type": "v1_sink"},
    },
    "edges": [
        {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sink", "to_port": "default"}
    ],
}


def _create_graph(client) -> str:
    r = client.post("/graphs/", json=GRAPH_PAYLOAD)
    assert r.status_code == 201
    return r.json()["id"]


def _start_run(client, graph_id) -> str:
    r = client.post(f"/runs/?graph_id={graph_id}")
    assert r.status_code == 201
    return r.json()["workflow_id"]


# ── start run ────────────────────────────────────────────────────────

def test_start_run_graph_not_found(client):
    r = client.post("/runs/?graph_id=nonexistent")
    assert r.status_code == 404


def test_start_run_invalid_graph_structure_returns_422(client):
    no_edges = {
        "name": "no edges",
        "nodes": {
            "t1":   {"id": "t1",   "type": "v1_trigger_1"},
            "sink": {"id": "sink", "type": "v1_sink"},
        },
        "edges": [],
    }
    r = client.post("/graphs/", json=no_edges)
    assert r.status_code == 201
    graph_id = r.json()["id"]

    r = client.post(f"/runs/?graph_id={graph_id}")
    assert r.status_code == 422
    body = r.json()["detail"]
    assert "invalid" in body["error"].lower()
    errors = body["validation_errors"]
    assert len(errors) > 0
    assert any("unconnected" in e for e in errors), f"Expected 'unconnected' in errors: {errors}"


def test_start_run_creates_run_record(client):
    graph_id = _create_graph(client)
    r = client.post(f"/runs/?graph_id={graph_id}")
    assert r.status_code == 201
    body = r.json()
    assert "workflow_id" in body
    assert body["graph_id"] == graph_id


# ── list runs ────────────────────────────────────────────────────────

def test_list_runs_graph_not_found(client):
    r = client.get("/runs/graph/nonexistent")
    assert r.status_code == 404


def test_list_runs_empty(client):
    graph_id = _create_graph(client)
    r = client.get(f"/runs/graph/{graph_id}")
    assert r.status_code == 200
    assert r.json() == []


def test_list_runs_returns_started_runs(client):
    graph_id = _create_graph(client)
    _start_run(client, graph_id)
    _start_run(client, graph_id)
    r = client.get(f"/runs/graph/{graph_id}")
    assert r.status_code == 200
    assert len(r.json()) == 2


# ── get run ──────────────────────────────────────────────────────────

def test_get_run_not_found(client):
    r = client.get("/runs/nonexistent-workflow-id")
    assert r.status_code == 404


def test_get_run_returns_status(client):
    graph_id = _create_graph(client)
    workflow_id = _start_run(client, graph_id)
    r = client.get(f"/runs/{workflow_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["workflow_id"] == workflow_id
    # `status` is now the structured dict from executor.status()
    assert "status" in body
    status = body["status"]
    assert {"phase", "pending", "completed", "message"} <= status.keys()


# ── status ───────────────────────────────────────────────────────────

def test_get_status_not_found(client):
    r = client.get("/runs/nonexistent/status")
    assert r.status_code == 404


def test_get_status_returns_temporal_status(client):
    graph_id = _create_graph(client)
    workflow_id = _start_run(client, graph_id)
    r = client.get(f"/runs/{workflow_id}/status")
    assert r.status_code == 200
    body = r.json()
    # /status now returns the structured dict directly.
    assert {"phase", "pending", "completed", "message"} <= body.keys()


# ── signals ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("endpoint", ["pause", "force-pause", "resume", "cancel"])
def test_signal_not_found(client, endpoint):
    r = client.post(f"/runs/nonexistent/{endpoint}")
    assert r.status_code == 404


def test_pause_run(client):
    graph_id = _create_graph(client)
    workflow_id = _start_run(client, graph_id)
    r = client.post(f"/runs/{workflow_id}/pause")
    assert r.status_code == 200
    assert r.json()["paused"] is True


def test_cancel_run(client):
    graph_id = _create_graph(client)
    workflow_id = _start_run(client, graph_id)
    r = client.post(f"/runs/{workflow_id}/cancel")
    assert r.status_code == 200
    assert r.json()["cancelled"] is True
