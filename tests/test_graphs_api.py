import pytest

VALID_PAYLOAD = {
    "name": "test graph",
    "nodes": {
        "t1":   {"id": "t1",   "type": "v1_trigger_1"},
        "sink": {"id": "sink", "type": "v1_sink"},
    },
    "edges": [
        {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sink", "to_port": "default"}
    ],
}

UPDATED_PAYLOAD = {
    "name": "renamed graph",
    "nodes": {
        "t1":   {"id": "t1",   "type": "v1_trigger_1"},
        "sink": {"id": "sink", "type": "v1_sink"},
    },
    "edges": [
        {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sink", "to_port": "default"}
    ],
}


def _create(client) -> str:
    r = client.post("/graphs/", json=VALID_PAYLOAD)
    assert r.status_code == 201
    return r.json()["id"]


# ── create ──────────────────────────────────────────────────────────

def test_create_graph_returns_201(client):
    r = client.post("/graphs/", json=VALID_PAYLOAD)
    assert r.status_code == 201
    body = r.json()
    assert "id" in body
    assert body["name"] == "test graph"
    assert body["valid"] is True


def test_create_graph_invalid_structure_returns_valid_false(client):
    no_edges = {
        "name": "no edges",
        "nodes": {
            "t1":   {"id": "t1",   "type": "v1_trigger_1"},
            "sink": {"id": "sink", "type": "v1_sink"},
        },
        "edges": [],
    }
    r = client.post("/graphs/", json=no_edges)
    assert r.status_code == 201      # graph is still saved
    body = r.json()
    assert body["valid"] is False
    errors = body["validation_errors"]
    assert len(errors) > 0
    # t1's output slot and sink's input port are both unconnected
    assert any("t1" in e for e in errors), f"Expected 't1' in errors: {errors}"
    assert any("unconnected" in e for e in errors), f"Expected 'unconnected' in errors: {errors}"


def test_create_graph_unknown_node_type_returns_422(client):
    bad = {**VALID_PAYLOAD, "nodes": {"n1": {"id": "n1", "type": "string"}}}
    r = client.post("/graphs/", json=bad)
    assert r.status_code == 422
    assert "Unknown node type" in r.json()["detail"]


def test_create_graph_missing_fields_returns_422(client):
    r = client.post("/graphs/", json={"name": "no nodes or edges"})
    assert r.status_code == 422


# ── list ─────────────────────────────────────────────────────────────

def test_list_graphs_empty(client):
    r = client.get("/graphs/")
    assert r.status_code == 200
    assert r.json() == []


def test_list_graphs_returns_created(client):
    _create(client)
    _create(client)
    r = client.get("/graphs/")
    assert r.status_code == 200
    assert len(r.json()) == 2


# ── get ──────────────────────────────────────────────────────────────

def test_get_graph_returns_full_data(client):
    graph_id = _create(client)
    r = client.get(f"/graphs/{graph_id}")
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == graph_id
    assert "nodes" in body
    assert "edges" in body
    assert "valid" in body


def test_get_graph_not_found(client):
    r = client.get("/graphs/nonexistent-id")
    assert r.status_code == 404


# ── update ───────────────────────────────────────────────────────────

def test_update_graph(client):
    graph_id = _create(client)
    r = client.put(f"/graphs/{graph_id}", json=UPDATED_PAYLOAD)
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "renamed graph"
    assert body["valid"] is True


def test_update_graph_not_found(client):
    r = client.put("/graphs/nonexistent-id", json=UPDATED_PAYLOAD)
    assert r.status_code == 404


def test_update_graph_unknown_node_type_returns_422(client):
    graph_id = _create(client)
    bad = {**UPDATED_PAYLOAD, "nodes": {"n1": {"id": "n1", "type": "bad_type"}}}
    r = client.put(f"/graphs/{graph_id}", json=bad)
    assert r.status_code == 422


# ── delete ───────────────────────────────────────────────────────────

def test_delete_graph(client):
    graph_id = _create(client)
    r = client.delete(f"/graphs/{graph_id}")
    assert r.status_code == 204
    assert client.get(f"/graphs/{graph_id}").status_code == 404


def test_delete_graph_not_found(client):
    r = client.delete("/graphs/nonexistent-id")
    assert r.status_code == 404
