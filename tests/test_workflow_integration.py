import time
import pytest
import httpx
from tests.helpers import build_v1_example

BASE_URL = "http://localhost:8000"
POLL_INTERVAL = 1
POLL_TIMEOUT  = 60


def _app_reachable() -> bool:
    try:
        httpx.get(f"{BASE_URL}/health", timeout=2).raise_for_status()
        return True
    except Exception:
        return False


skip_if_offline = pytest.mark.skipif(
    not _app_reachable(),
    reason="FastAPI app not reachable — start the stack before running integration tests",
)


def _create_graph() -> str:
    g = build_v1_example()
    dumped = g.model_dump()
    payload = {"name": "v1_example", "nodes": dumped["nodes"], "edges": dumped["edges"]}
    r = httpx.post(f"{BASE_URL}/graphs/", json=payload, timeout=10)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _start_run(graph_id: str) -> str:
    r = httpx.post(f"{BASE_URL}/runs/?graph_id={graph_id}", timeout=10)
    assert r.status_code == 201, r.text
    return r.json()["workflow_id"]


def _get_status(workflow_id: str) -> dict:
    # Endpoint now returns {phase, pending, completed, message}
    r = httpx.get(f"{BASE_URL}/runs/{workflow_id}/status", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def _poll_for_status(workflow_id: str, expected: str, timeout: int = POLL_TIMEOUT) -> dict:
    # `expected` is matched against the human-readable `message` field — keeps
    # existing call sites ("RUNNING", "SOFT PAUS", "FORCE PAUSED", "COMPLETED")
    # working without changes.
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = _get_status(workflow_id)
        if expected in status["message"]:
            return status
        time.sleep(POLL_INTERVAL)
    pytest.fail(
        f"Timed out waiting for '{expected}', last status: {_get_status(workflow_id)['message']}"
    )


@skip_if_offline
def test_workflow_starts_and_reports_running():
    graph_id = _create_graph()
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "RUNNING")
    assert "RUNNING" in status["message"]


@skip_if_offline
def test_force_pause_changes_status():
    graph_id = _create_graph()
    workflow_id = _start_run(graph_id)
    try:
        _poll_for_status(workflow_id, "RUNNING")

        r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/force-pause", timeout=10)
        assert r.status_code == 200

        status = _poll_for_status(workflow_id, "FORCE PAUSED")
        assert "FORCE PAUSED" in status["message"]
    finally:
        httpx.post(f"{BASE_URL}/runs/{workflow_id}/cancel", timeout=10)


@skip_if_offline
def test_soft_pause_changes_status():
    graph_id = _create_graph()
    workflow_id = _start_run(graph_id)
    try:
        _poll_for_status(workflow_id, "RUNNING")

        r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/pause", timeout=10)
        assert r.status_code == 200

        status = _poll_for_status(workflow_id, "SOFT PAUS")
        assert "SOFT PAUS" in status["message"]
    finally:
        httpx.post(f"{BASE_URL}/runs/{workflow_id}/cancel", timeout=10)


@skip_if_offline
def test_resume_after_force_pause():
    graph_id = _create_graph()
    workflow_id = _start_run(graph_id)
    _poll_for_status(workflow_id, "RUNNING")

    httpx.post(f"{BASE_URL}/runs/{workflow_id}/force-pause", timeout=10)
    _poll_for_status(workflow_id, "FORCE PAUSED")

    r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/resume", timeout=10)
    assert r.status_code == 200

    status = _poll_for_status(workflow_id, "RUNNING")
    assert "RUNNING" in status["message"]


@skip_if_offline
def test_signaling_completed_workflow_returns_409():
    graph_id = _create_graph()
    workflow_id = _start_run(graph_id)
    _poll_for_status(workflow_id, "COMPLETED", timeout=POLL_TIMEOUT)

    for endpoint in ["pause", "force-pause", "resume"]:
        r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/{endpoint}", timeout=10)
        assert r.status_code == 409, f"{endpoint} expected 409, got {r.status_code}"
