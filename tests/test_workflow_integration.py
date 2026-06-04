import time
import pytest
import httpx

BASE_URL = "http://localhost:8000"
POLL_INTERVAL = 1   # seconds between status polls
POLL_TIMEOUT  = 60  # seconds before giving up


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


def _start_workflow() -> str:
    response = httpx.post(f"{BASE_URL}/workflows/start", timeout=10)
    assert response.status_code == 200, response.text
    return response.json()["workflow-id"]


def _get_status(workflow_id: str) -> str:
    response = httpx.get(f"{BASE_URL}/workflows/{workflow_id}/status", timeout=10)
    assert response.status_code == 200, response.text
    return response.json()["status"]


def _poll_for_status(workflow_id: str, expected: str, timeout: int = POLL_TIMEOUT) -> str:
    """Poll until status contains expected substring or timeout."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = _get_status(workflow_id)
        if expected in status:
            return status
        time.sleep(POLL_INTERVAL)
    pytest.fail(f"Timed out waiting for status to contain '{expected}', last status: {_get_status(workflow_id)}")


@skip_if_offline
def test_workflow_starts_and_reports_running():
    workflow_id = _start_workflow()
    status = _poll_for_status(workflow_id, "RUNNING")
    assert "RUNNING" in status


@skip_if_offline
def test_force_pause_changes_status():
    workflow_id = _start_workflow()
    _poll_for_status(workflow_id, "RUNNING")

    response = httpx.post(f"{BASE_URL}/workflows/{workflow_id}/force-pause", timeout=10)
    assert response.status_code == 200

    status = _poll_for_status(workflow_id, "FORCE PAUSED")
    assert "FORCE PAUSED" in status


@skip_if_offline
def test_soft_pause_changes_status():
    workflow_id = _start_workflow()
    _poll_for_status(workflow_id, "RUNNING")

    response = httpx.post(f"{BASE_URL}/workflows/{workflow_id}/pause", timeout=10)
    assert response.status_code == 200

    status = _poll_for_status(workflow_id, "SOFT PAUSED")
    assert "SOFT PAUSED" in status


@skip_if_offline
def test_resume_after_force_pause():
    workflow_id = _start_workflow()
    _poll_for_status(workflow_id, "RUNNING")

    httpx.post(f"{BASE_URL}/workflows/{workflow_id}/force-pause", timeout=10)
    _poll_for_status(workflow_id, "FORCE PAUSED")

    response = httpx.post(f"{BASE_URL}/workflows/{workflow_id}/resume", timeout=10)
    assert response.status_code == 200

    status = _poll_for_status(workflow_id, "RUNNING")
    assert "RUNNING" in status


@skip_if_offline
def test_signaling_completed_workflow_returns_409():
    workflow_id = _start_workflow()
    _poll_for_status(workflow_id, "COMPLETED", timeout=POLL_TIMEOUT)

    for endpoint in ["pause", "force-pause", "resume"]:
        response = httpx.post(f"{BASE_URL}/workflows/{workflow_id}/{endpoint}", timeout=10)
        assert response.status_code == 409, f"{endpoint} expected 409, got {response.status_code}"
