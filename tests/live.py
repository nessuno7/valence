"""Shared client for the live-stack integration tests.

Thin wrappers over the real HTTP API — create graphs/subgraphs, start runs, poll
status, provide input — plus the offline-skip marker. Tests drive the app exactly as
a real client would (create a graph, POST /runs, poll /runs/{id}/status) and NEVER by
constructing executor inputs or calling GraphExecutor directly, so they stay decoupled
from the engine's internals: a refactor of BaseExecutorInput / the executor no longer
forces a test rewrite.

Runs inside the app container (`make test`) or on the host with the stack up
(`make up`); either way localhost:8000 reaches the API. The single place any endpoint
interaction lives — add new helpers here, not in individual test modules.
"""
import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path

import httpx
import pytest

BASE_URL = "http://localhost:8000"
POLL_INTERVAL = 1
POLL_TIMEOUT = 60
LOOP_POLL_TIMEOUT = 180  # loops / maps / nested subgraphs do more work — more headroom

# Collection[IntBox] as a contract type spec: a Collection container over the built-in
# IntBox dev schema {value:int}. Resolves to the same cached pydantic Collection[IntBox]
# a map node resolves from its doubler-subgraph boundary, so edge identity checks pass.
COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def uid(prefix: str) -> str:
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def post(client, path: str, body: dict) -> dict:
    r = client.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def ensure(client, path: str, body: dict) -> str:
    """Idempotently create a STABLY-NAMED shared building block (schema/contract/node)
    and return its name. A 201 means this run created it (it must have validated); a
    409 means a previous run already did — the routers reject duplicate names, so a
    fixed name is created exactly once and then reused by every run and every test.
    Either way a row named body['name'] now exists and is referenceable by name in a
    contract/node/graph. Use this — never a uuid-suffixed name — for anything more than
    one test needs, so the shape lives in the DB once instead of once per run."""
    r = client.post(path, json=body)
    if r.status_code == 409:
        return body["name"]
    assert r.status_code == 201, r.text
    assert r.json()["valid"], r.text
    return body["name"]


def app_reachable() -> bool:
    try:
        httpx.get(f"{BASE_URL}/health", timeout=2).raise_for_status()
        return True
    except Exception:
        return False


skip_if_offline = pytest.mark.skipif(
    not app_reachable(),
    reason="FastAPI app not reachable — start the stack (`make up`) before integration tests",
)


# Workflows started during the current test. `start_run` appends here; the autouse
# fixture in conftest terminates them all in teardown so no run is left RUNNING on
# Temporal (loop / user-input runs in particular park indefinitely).
started_workflows: list[str] = []


# ── graph / subgraph creation ────────────────────────────────────────────────
def create_graph_from(graph_def, name: str) -> str:
    """Create a graph from a GraphDef built by tests.helpers (dev-node graphs)."""
    dumped = graph_def.model_dump()
    payload = {"name": name, "nodes": dumped["nodes"], "edges": dumped["edges"]}
    r = httpx.post(f"{BASE_URL}/graphs/", json=payload, timeout=10)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def create_graph_payload(payload: dict) -> str:
    """Create a graph straight from a raw API payload (e.g. graphs embedding a
    subgraph node, which the GraphBuilder helpers don't construct)."""
    r = httpx.post(f"{BASE_URL}/graphs/", json=payload, timeout=10)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["valid"] is True, f"graph not valid: {body['validation_errors']}"
    return body["id"]


def create_subgraph(payload: dict) -> str:
    r = httpx.post(f"{BASE_URL}/subgraphs/", json=payload, timeout=10)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["valid"] is True, body
    return body["id"]


# ── file uploads ──────────────────────────────────────────────────────────────
def upload_file(graph_id: str, node_id: str, path: Path, content_type: str) -> dict:
    """Real 3-step upload for a file/folder input node: presign (reserve a pending
    row + key) -> PUT the bytes to the presigned URL (what the browser does) ->
    complete (server verifies + marks 'uploaded'). Against the default store, so no
    cloud-binding seeding is needed. The presigned URL points at the public S3
    endpoint (localhost:9000) — run on the host, not inside the app container."""
    data = path.read_bytes()
    pre = httpx.post(
        f"{BASE_URL}/graphs/{graph_id}/nodes/{node_id}/files:presign",
        json={"filename": path.name, "content_type": content_type, "size_bytes": len(data)},
        timeout=10,
    )
    assert pre.status_code == 201, pre.text
    presign = pre.json()

    put = httpx.put(presign["upload_url"], content=data,
                     headers={"Content-Type": content_type}, timeout=30)
    assert put.status_code in (200, 204), f"PUT to store failed: {put.status_code} {put.text}"

    done = httpx.post(
        f"{BASE_URL}/graphs/{graph_id}/nodes/{node_id}/files/{presign['file_id']}:complete",
        timeout=10,
    )
    assert done.status_code == 200, done.text
    return done.json()


def sign_webhook_body(webhook_secret: str, raw_body: bytes) -> str:
    """`X-Signature` value the server expects: sha256=<hex HMAC-SHA256 of the raw
    request body, keyed by the graph's webhook secret> — must match
    verify_webhook_signature in app/core/security.py byte-for-byte."""
    return "sha256=" + hmac.new(webhook_secret.encode(), raw_body, hashlib.sha256).hexdigest()


# ── runs ─────────────────────────────────────────────────────────────────────
def start_run(graph_id: str, external_inputs: dict[str, dict] | None = None,
              webhook_secret: str | None = None) -> str:
    # external_inputs seeds ExternalInput nodes (webhook payloads) at run start —
    # {node_id: payload}. Omitted -> plain POST, unchanged for every existing caller.
    # A non-empty external_inputs now needs an X-Signature header (HMAC'd with the
    # graph's one-time webhook_secret from POST /graphs/) or the API 403s before
    # ever looking at the payload — pass the graph's secret whenever seeding one.
    if external_inputs:
        raw = json.dumps({"external_inputs": external_inputs}).encode()
        headers = {"Content-Type": "application/json"}
        if webhook_secret is not None:
            headers["X-Signature"] = sign_webhook_body(webhook_secret, raw)
        r = httpx.post(f"{BASE_URL}/runs/?graph_id={graph_id}", content=raw, headers=headers, timeout=10)
    else:
        body = {"external_inputs": external_inputs} if external_inputs is not None else None
        r = httpx.post(f"{BASE_URL}/runs/?graph_id={graph_id}", json=body, timeout=10)
    assert r.status_code == 201, r.text
    workflow_id = r.json()["workflow_id"]
    started_workflows.append(workflow_id)  # tracked for teardown termination
    return workflow_id


def get_status(workflow_id: str) -> dict:
    r = httpx.get(f"{BASE_URL}/runs/{workflow_id}/status", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def provide_input(workflow_id: str, node_id: str, value: dict):
    return httpx.post(
        f"{BASE_URL}/runs/{workflow_id}/input",
        json={"node_id": node_id, "value": value},
        timeout=10,
    )


def pause_run(workflow_id: str) -> dict:
    # Soft pause: lets in-flight tasks finish, then holds before the next ready batch.
    r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/pause", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def resume_run(workflow_id: str) -> dict:
    r = httpx.post(f"{BASE_URL}/runs/{workflow_id}/resume", timeout=10)
    assert r.status_code == 200, r.text
    return r.json()


def terminate_run(workflow_id: str):
    try:
        httpx.post(f"{BASE_URL}/runs/{workflow_id}/terminate", timeout=10)
    except Exception:
        pass  # best-effort cleanup — never fail on teardown


# ── polling ──────────────────────────────────────────────────────────────────
def poll_for_status(workflow_id: str, expected: str, timeout: int = POLL_TIMEOUT) -> dict:
    # `expected` is matched against the human-readable `message` field
    # ("RUNNING", "SOFT PAUS", "FORCE PAUSED", "COMPLETED", …).
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = get_status(workflow_id)
        if expected in status["message"]:
            return status
        if status.get("phase") in TERMINAL_PHASES:  # settled on a terminal state whose message isn't `expected`
            pytest.fail(f"run reached terminal phase '{status['phase']}' while waiting for '{expected}': {status}")
        time.sleep(POLL_INTERVAL)
    pytest.fail(f"Timed out waiting for '{expected}', last status: {get_status(workflow_id)['message']}")


# Terminal phases a run can settle into. Reaching one that ISN'T what a poll is
# waiting for means the run is dead — keep spinning to the timeout and the test
# just hangs, so short-circuit to an immediate, informative failure instead.
TERMINAL_PHASES = frozenset({"completed", "failed", "cancelled", "terminated", "timed_out"})


def poll_for_phase(workflow_id: str, phase: str, timeout: int = POLL_TIMEOUT) -> dict:
    # Wait until the run reaches a given terminal/live `phase` (e.g. "failed").
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = get_status(workflow_id)
        if last.get("phase") == phase:
            return last
        if last.get("phase") in TERMINAL_PHASES:  # settled on a DIFFERENT terminal state → never coming back
            pytest.fail(f"run reached terminal phase '{last['phase']}' while waiting for '{phase}': {last}")
        time.sleep(POLL_INTERVAL)
    pytest.fail(f"Timed out waiting for phase '{phase}', last status: {last}")


# ── run logs: SSE event stream + child-run cache ─────────────────────────────
def stream_events(workflow_id: str, timeout: int = POLL_TIMEOUT) -> list[dict]:
    """Consume the run's Server-Sent-Events history stream to completion and return
    the parsed per-event `data:` payloads (event_id/event_type/summary/raw/…).

    Consuming the stream is ALSO what triggers the ChildRun backfill for that run's
    child-workflow events, so a test must let this finish before asserting on
    /child-runs. Only safe on a settled run — a live run's stream never ends.
    """
    events: list[dict] = []
    url = f"{BASE_URL}/runs/{workflow_id}/events/stream"
    with httpx.stream("GET", url, timeout=timeout) as r:
        r.raise_for_status()
        event_name = None  # SSE `event:` line for the message currently being read
        for line in r.iter_lines():
            if not line:                       # blank line terminates one SSE message
                event_name = None
                continue
            if line.startswith("event:"):
                event_name = line.partition(":")[2].strip()
            elif line.startswith("data:"):
                data = line.partition(":")[2].strip()
                if event_name == "done":       # trailer that closes the stream
                    break
                if event_name == "error":      # worker gone / mid-stream failure
                    continue
                events.append(json.loads(data))
    return events


def list_child_runs(parent_workflow_id: str) -> list[dict]:
    """Immediate child workflows of a run (root or a nested child), as backfilled by
    stream_events. Ordered by map index then start time."""
    r = httpx.get(f"{BASE_URL}/child-runs/parent/{parent_workflow_id}", timeout=10)
    r.raise_for_status()
    return r.json()


def list_subgraph_runs(subgraph_id: str) -> list[dict]:
    """Every recorded run of a subgraph across all parents (library view), most
    recent first."""
    r = httpx.get(f"{BASE_URL}/child-runs/subgraph/{subgraph_id}", timeout=10)
    r.raise_for_status()
    return r.json()


def get_child_run(child_workflow_id: str) -> httpx.Response:
    """Raw response so callers can assert on 404 as well as the row."""
    return httpx.get(f"{BASE_URL}/child-runs/{child_workflow_id}", timeout=10)


def delete_child_run(child_workflow_id: str) -> httpx.Response:
    return httpx.delete(f"{BASE_URL}/child-runs/{child_workflow_id}", timeout=10)


def delete_child_subtree(root_workflow_id: str) -> dict:
    r = httpx.delete(f"{BASE_URL}/child-runs/root/{root_workflow_id}", timeout=10)
    r.raise_for_status()
    return r.json()


def poll_for_awaiting(workflow_id: str, node_id: str, timeout: int = POLL_TIMEOUT) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = get_status(workflow_id)
        if node_id in (status.get("awaiting_input") or {}):
            return status
        time.sleep(POLL_INTERVAL)
    pytest.fail(
        f"Timed out waiting for node '{node_id}' to await input, "
        f"last awaiting_input: {get_status(workflow_id).get('awaiting_input')}"
    )


def poll_for_awaiting_value(workflow_id: str, node_id: str, expected: dict,
                            timeout: int = POLL_TIMEOUT) -> dict:
    # awaiting_input[node_id] is an envelope {"incoming", "rejected", "node_type"}; a
    # refused submission is echoed into `rejected` (not `incoming`, which keeps the
    # real upstream payload), so compare against that (not the whole envelope).
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = get_status(workflow_id)
        if (status.get("awaiting_input") or {}).get(node_id, {}).get("rejected") == expected:
            return status
        time.sleep(POLL_INTERVAL)
    pytest.fail(
        f"Timed out waiting for awaiting_input['{node_id}'] == {expected}, "
        f"last: {(get_status(workflow_id).get('awaiting_input') or {}).get(node_id)}"
    )
