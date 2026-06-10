import time
import pytest
import httpx
from tests.helpers import build_v1_example, build_v1_simple_loop, build_v1_nested_loop

BASE_URL = "http://localhost:8000"
POLL_INTERVAL = 1
POLL_TIMEOUT  = 60
LOOP_POLL_TIMEOUT = 180  # nested loops do more iterations, give them more headroom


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
    return _create_graph_from(build_v1_example(), "v1_example")


def _create_graph_from(graph_def, name: str) -> str:
    dumped = graph_def.model_dump()
    payload = {"name": name, "nodes": dumped["nodes"], "edges": dumped["edges"]}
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


# ──────────────────────────────────────────────────────────────────────────────
# Loop tests
# ──────────────────────────────────────────────────────────────────────────────


@skip_if_offline
def test_simple_loop_completes_via_max_iters():
    # max_iters=3, condition=1000 ensures break is triggered by iteration count
    # rather than the sum threshold. Verifies the basic loop machinery: sticky
    # readiness, run_count plumbing, tuple unpacking, "loop" port pop after run.
    g = build_v1_simple_loop(condition=1000, max_iters=3)
    graph_id = _create_graph_from(g, "v1_simple_loop_max_iters")
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]


@skip_if_offline
def test_simple_loop_completes_via_condition():
    # condition=20, max_iters=100 makes the loop break on the sum check rather
    # than the iteration guard. sum goes 6 → 12 → 24 (>20 → break on iter 3).
    g = build_v1_simple_loop(condition=20, max_iters=100)
    graph_id = _create_graph_from(g, "v1_simple_loop_condition")
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]


@skip_if_offline
def test_nested_loop_completes():
    # Outer runs to its own max_iters; inner counter must reset on each outer
    # re-entry, otherwise inner breaks immediately on outer iter 2+ and the
    # workflow finishes prematurely (or never).
    g = build_v1_nested_loop(outer_max=2, inner_max=3, condition=1000)
    graph_id = _create_graph_from(g, "v1_nested_loop")
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]


@skip_if_offline
def test_simple_loop_completed_task_count():
    # Deterministic check: with max_iters=5, condition=1000 the loop fires 6
    # times (5 continues + 1 break) and the body fires 5 times. Total nodes
    # completed: t1 + t2 + loop*6 + p2*5 + m1 + sink = 15.
    # Catches both "loop never iterated" (count too low) and "spurious
    # downstream dispatch" (count too high, e.g. from the slot-routing bug
    # where loop break re-fed p2 with stale items).
    g = build_v1_simple_loop(condition=1000, max_iters=5)
    graph_id = _create_graph_from(g, "v1_simple_loop_count")
    workflow_id = _start_run(graph_id)
    _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)

    status = _get_status(workflow_id)
    assert status["completed"] == 15, (
        f"expected 15 completed tasks (t1+t2+loop*6+p2*5+m1+sink), got {status['completed']}"
    )
