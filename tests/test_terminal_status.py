"""Router-level terminal-status detection + DB write-back.

These exercise app/api/routers/workflow_runs.py:_resolve_status without a live
Temporal: the `client` and `mock_temporal` fixtures resolve to the same mock
instance per-test, so a test can override the shared handle's describe()/result()
to simulate a closed workflow. The executor itself (raising ApplicationError) is
covered by the @skip_if_offline integration tests — here we only verify the
router maps a closed execution to the right payload and caches it in the DB.
"""
from unittest.mock import AsyncMock, MagicMock

from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from temporalio.exceptions import ApplicationError

GRAPH_PAYLOAD = {
    "name": "terminal status graph",
    "nodes": {
        "t1":   {"id": "t1",   "type": "v1_trigger_1"},
        "sink": {"id": "sink", "type": "v1_sink"},
    },
    "edges": [
        {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sink", "to_port": "default"}
    ],
}


def _start_run(client) -> str:
    r = client.post("/graphs/", json=GRAPH_PAYLOAD)
    assert r.status_code == 201
    graph_id = r.json()["id"]
    r = client.post(f"/runs/?graph_id={graph_id}")
    assert r.status_code == 201
    return r.json()["workflow_id"]


def _set_status(handle, status_enum):
    desc = MagicMock()
    desc.status = status_enum
    handle.describe = AsyncMock(return_value=desc)


def _set_failed(handle, *, node_id, message, err_type):
    """Make describe() report FAILED and result() raise the same shape the
    executor produces: ApplicationError(msg, node_id, message, type=...)."""
    _set_status(handle, WorkflowExecutionStatus.FAILED)
    cause = ApplicationError("activity raised", node_id, message, type=err_type, non_retryable=True)
    handle.result = AsyncMock(side_effect=WorkflowFailureError(cause=cause))


# ── terminal mappings ────────────────────────────────────────────────

def test_completed_workflow_maps_to_completed(client, mock_temporal):
    workflow_id = _start_run(client)
    _set_status(mock_temporal.get_workflow_handle.return_value, WorkflowExecutionStatus.COMPLETED)

    body = client.get(f"/runs/{workflow_id}/status").json()
    assert body["phase"] == "completed"
    assert body["failed_node"] is None


def test_cancelled_workflow_maps_to_cancelled(client, mock_temporal):
    workflow_id = _start_run(client)
    _set_status(mock_temporal.get_workflow_handle.return_value, WorkflowExecutionStatus.CANCELED)

    body = client.get(f"/runs/{workflow_id}/status").json()
    assert body["phase"] == "cancelled"


def test_terminated_workflow_maps_to_terminated(client, mock_temporal):
    workflow_id = _start_run(client)
    _set_status(mock_temporal.get_workflow_handle.return_value, WorkflowExecutionStatus.TERMINATED)

    body = client.get(f"/runs/{workflow_id}/status").json()
    assert body["phase"] == "terminated"


# ── failure surfacing ────────────────────────────────────────────────

def test_node_failure_surfaces_failed_node(client, mock_temporal):
    workflow_id = _start_run(client)
    _set_failed(
        mock_temporal.get_workflow_handle.return_value,
        node_id="sink", message="boom", err_type="NodeExecutionFailed",
    )

    body = client.get(f"/runs/{workflow_id}/status").json()
    assert body["phase"] == "failed"
    assert body["failed_node"] == "sink"
    assert "NodeExecutionFailed" in body["message"]
    assert "boom" in body["message"]


def test_user_input_invalid_surfaces(client, mock_temporal):
    workflow_id = _start_run(client)
    _set_failed(
        mock_temporal.get_workflow_handle.return_value,
        node_id="user_1", message="invalid after 3 attempts", err_type="UserInputInvalid",
    )

    body = client.get(f"/runs/{workflow_id}/status").json()
    assert body["phase"] == "failed"
    assert body["failed_node"] == "user_1"
    assert "UserInputInvalid" in body["message"]


# ── DB write-back / caching ──────────────────────────────────────────

def test_terminal_status_cached_in_db(client, mock_temporal):
    handle = mock_temporal.get_workflow_handle.return_value
    workflow_id = _start_run(client)
    _set_failed(handle, node_id="sink", message="boom", err_type="NodeExecutionFailed")

    first = client.get(f"/runs/{workflow_id}/status").json()
    assert first["phase"] == "failed"
    assert handle.describe.call_count == 1

    # Second read must be served from the DB cache — Temporal is never touched
    # again (no describe(), no result()).
    second = client.get(f"/runs/{workflow_id}/status").json()
    assert second["phase"] == "failed"
    assert second["failed_node"] == "sink"
    assert handle.describe.call_count == 1, "terminal status should be cached, not re-queried"


def test_running_workflow_not_cached(client, mock_temporal):
    handle = mock_temporal.get_workflow_handle.return_value  # describe → RUNNING by default
    workflow_id = _start_run(client)

    client.get(f"/runs/{workflow_id}/status")
    client.get(f"/runs/{workflow_id}/status")
    # A live run is re-described every poll (nothing persisted to short-circuit).
    assert handle.describe.call_count == 2
