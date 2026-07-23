import time
from pathlib import Path
import httpx
from tests.helpers import (
    build_v1_example,
    build_v1_simple_loop,
    build_v1_nested_loop,
    build_v1_user_input,
    build_v1_two_user_inputs,
    build_v1_loop_with_user_input,
)
from tests.live import (
    BASE_URL,
    POLL_INTERVAL,
    POLL_TIMEOUT,
    LOOP_POLL_TIMEOUT,
    skip_if_offline,
    create_graph_from as _create_graph_from,
    create_graph_payload as _create_graph_payload,
    start_run as _start_run,
    get_status as _get_status,
    provide_input as _provide_input,
    poll_for_status as _poll_for_status,
    poll_for_phase as _poll_for_phase,
    poll_for_awaiting as _poll_for_awaiting,
    poll_for_awaiting_value as _poll_for_awaiting_value,
)


def _create_graph() -> str:
    return _create_graph_from(build_v1_example(), "v1_example")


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
def test_simple_loop_completes():
    # max_iters=5, condition=1000: the loop fires 6 times (5 continues + 1
    # break) and reaches COMPLETED. (The exact completed-task count is no longer
    # asserted: a terminal run reports completed:0 — the live node counts only
    # exist while the workflow is RUNNING, so there's no reliable post-terminal
    # count to check.)
    g = build_v1_simple_loop(condition=1000, max_iters=5)
    graph_id = _create_graph_from(g, "v1_simple_loop_count")
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]


# ──────────────────────────────────────────────────────────────────────────────
# User-input tests
# ──────────────────────────────────────────────────────────────────────────────


@skip_if_offline
def test_user_input_node_awaits_then_completes():
    # The user_trigger has no upstream inputs, so it parks in awaiting_input
    # immediately. Supplying a schema-valid { number, name } lets it run and the
    # graph reaches COMPLETED.
    graph_id = _create_graph_from(build_v1_user_input(), "v1_user_input_ok")
    workflow_id = _start_run(graph_id)

    _poll_for_awaiting(workflow_id, "u1")
    r = _provide_input(workflow_id, "u1", {"number": 7, "name": "ada"})
    assert r.status_code == 200, r.text
    assert r.json()["provided"] is True

    status = _poll_for_status(workflow_id, "COMPLETED")
    assert "COMPLETED" in status["message"]


@skip_if_offline
def test_user_input_to_non_awaiting_node_returns_409():
    # Providing input to a node that isn't currently asking is rejected.
    graph_id = _create_graph_from(build_v1_user_input(), "v1_user_input_409")
    workflow_id = _start_run(graph_id)
    _poll_for_awaiting(workflow_id, "u1")

    r = _provide_input(workflow_id, "sink", {"number": 1, "name": "x"})
    assert r.status_code == 409, r.text


@skip_if_offline
def test_user_input_invalid_fails_workflow():
    # Each invalid submission is consumed and rejected while the node keeps
    # awaiting; only after MAX_ATTEMPTS (3) *distinct* invalid submissions does
    # _await_input give up and fail the workflow with a non-retryable
    # UserInputInvalid ApplicationError. The router surfaces the culprit node id
    # (failed_node) and the typed message.
    graph_id = _create_graph_from(build_v1_user_input(), "v1_user_input_bad")
    workflow_id = _start_run(graph_id)
    _poll_for_awaiting(workflow_id, "u1")

    # First two submissions are missing the required `name` field → rejected.
    # Distinct `number`s let us confirm each was consumed (the node echoes the
    # last rejected value into awaiting_input's `rejected` field — `incoming`
    # keeps the real upstream payload) before sending the next, so the three
    # attempts can't collapse into one.
    for number in (7, 8):
        r = _provide_input(workflow_id, "u1", {"number": number})
        assert r.status_code == 200, r.text
        _poll_for_awaiting_value(workflow_id, "u1", {"number": number})

    # Third invalid submission exhausts the attempt budget → workflow fails.
    r = _provide_input(workflow_id, "u1", {"number": 9})
    assert r.status_code == 200, r.text

    status = _poll_for_phase(workflow_id, "failed")
    assert status["failed_node"] == "u1"
    assert "UserInputInvalid" in status["message"]


@skip_if_offline
def test_multiple_user_inputs_await_concurrently():
    # Two user_trigger nodes have no upstream inputs, so both park in
    # awaiting_input at the same time. The workflow only completes once *both*
    # receive a valid value — exercises multiple nodes awaiting input at once.
    graph_id = _create_graph_from(build_v1_two_user_inputs(), "v1_two_user_inputs")
    workflow_id = _start_run(graph_id)

    _poll_for_awaiting(workflow_id, "u1")
    status = _poll_for_awaiting(workflow_id, "u2")
    awaiting = status.get("awaiting_input") or {}
    assert "u1" in awaiting and "u2" in awaiting, f"both nodes should await at once: {awaiting}"

    assert _provide_input(workflow_id, "u1", {"number": 1, "name": "ada"}).status_code == 200
    assert _provide_input(workflow_id, "u2", {"number": 2, "name": "lin"}).status_code == 200

    status = _poll_for_status(workflow_id, "COMPLETED")
    assert "COMPLETED" in status["message"]


@skip_if_offline
def test_user_input_inside_loop_asked_each_iteration():
    # A user_multiplier sits in the loop body, so it parks awaiting input on every
    # `continue`. We feed it once per iteration until the loop breaks on max_iters
    # and the graph completes — exercises repeated user input within one loop.
    g = build_v1_loop_with_user_input(max_iters=3, condition=1000)
    graph_id = _create_graph_from(g, "v1_loop_with_user_input")
    workflow_id = _start_run(graph_id)

    # The loop multiplies the items each pass, so each fresh await carries a
    # different `incoming` payload — only provide when it changes, so we count one
    # provide per iteration (never collapsing two into the same await).
    deadline = time.time() + LOOP_POLL_TIMEOUT
    provided = 0
    last_incoming = None
    while time.time() < deadline:
        status = _get_status(workflow_id)
        if "COMPLETED" in status["message"]:
            break
        incoming = (status.get("awaiting_input") or {}).get("um", {}).get("incoming")
        if incoming is not None and incoming != last_incoming:
            last_incoming = incoming
            if _provide_input(workflow_id, "um", {"condition": 2}).status_code == 200:
                provided += 1
        time.sleep(POLL_INTERVAL)

    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]
    assert provided >= 2, f"expected the loop body to ask for input multiple times, got {provided}"


# ──────────────────────────────────────────────────────────────────────────────
# Subgraph execution
# ──────────────────────────────────────────────────────────────────────────────


@skip_if_offline
def test_graph_with_subgraph_node_runs_and_emits_terminal_output():
    # Regression for "subgraph run → 0 completed nodes / no terminal output":
    # GrapExecutor must seed `ready` so the trigger fires, the subgraph child
    # workflow executes, and the downstream sink emits its terminal envelope.

    # child subgraph: a lone processor exposes external in/out "p.default"
    rc = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={"name": "child_sg", "nodes": {"p": {"id": "p", "type": "v1_proc_1"}}, "edges": []},
        timeout=10,
    )
    assert rc.status_code == 201, rc.text
    cb = rc.json()
    assert cb["valid"] is True, cb
    child_id = cb["id"]

    # parent graph: trigger → subgraph(p.default) → sink
    parent = {
        "name": "parent_with_subgraph",
        "nodes": {
            "t1": {"id": "t1", "type": "v1_trigger_1"},
            "sg": {"id": "sg", "type": f"base_subgraph.{child_id}", "config": {"subgraph_id": child_id}},
            "sink": {"id": "sink", "type": "v1_sink"},
        },
        "edges": [
            {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sg", "to_port": "p.default"},
            {"from_node_id": "sg", "from_slot": "p.default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    graph_id = _create_graph_payload(parent)
    workflow_id = _start_run(graph_id)

    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]
    # the sink emitted its named-field output → proves nodes ran (not "0 completed")
    result = status.get("result") or {}
    assert "sink" in result, f"expected sink terminal output, got: {result}"
    assert "number" in result["sink"] and "name" in result["sink"], result["sink"]


@skip_if_offline
def test_nested_subgraph_runs_and_emits_terminal_output():
    # Two levels of nesting (parent → middle → inner). The builder must collect
    # BOTH subgraph defs into the flat subgraph_dict and seed them into the
    # executor before startup; if the inner def didn't bubble up through the
    # middle builder, the middle child would miss it in _subgraphs_dict and the run
    # would fail (subgraph_node_init). Also checks the boundary re-exposes through
    # each level (inner "p.default" → middle "s.p.default").

    # inner: lone processor, external in/out "p.default" (TriggerOutput->TriggerOutput)
    ri = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={"name": "inner_sg", "nodes": {"p": {"id": "p", "type": "v1_proc_1"}}, "edges": []},
        timeout=10,
    )
    assert ri.status_code == 201, ri.text
    inner = ri.json()
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    # middle: a single subgraph node referencing inner → re-exposes "s.p.default"
    rm = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={
            "name": "middle_sg",
            "nodes": {"s": {"id": "s", "type": f"base_subgraph.{inner_id}",
                            "config": {"subgraph_id": inner_id}}},
            "edges": [],
        },
        timeout=10,
    )
    assert rm.status_code == 201, rm.text
    middle = rm.json()
    assert middle["valid"] is True, middle
    middle_id = middle["id"]

    # parent: trigger → middle-subgraph("s.p.default") → sink
    parent = {
        "name": "parent_nested_subgraph",
        "nodes": {
            "t1": {"id": "t1", "type": "v1_trigger_1"},
            "sg": {"id": "sg", "type": f"base_subgraph.{middle_id}",
                   "config": {"subgraph_id": middle_id}},
            "sink": {"id": "sink", "type": "v1_sink"},
        },
        "edges": [
            {"from_node_id": "t1", "from_slot": "default",       "to_node_id": "sg",   "to_port": "s.p.default"},
            {"from_node_id": "sg", "from_slot": "s.p.default",   "to_node_id": "sink", "to_port": "default"},
        ],
    }
    graph_id = _create_graph_payload(parent)
    workflow_id = _start_run(graph_id)

    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]
    # t1 {10,"nicola"} → inner p1 doubles number + prefixes name → {20, "Stagista: nicola"}
    result = status.get("result") or {}
    assert result.get("sink") == {"number": 20, "name": "Stagista: nicola"}, result


# ──────────────────────────────────────────────────────────────────────────────
# Subgraph file seeding — file/folder nodes INSIDE a subgraph are seeded at run
# start. start_run walks every collected subgraph def (not just top-level nodes),
# so a missing upload for a subgraph-internal file node blocks the run up front.
# ──────────────────────────────────────────────────────────────────────────────


@skip_if_offline
def test_subgraph_file_node_without_upload_blocks_run_at_seeding():
    # A file node lives INSIDE a subgraph; the parent graph has only the subgraph
    # node. With no file uploaded, the run must be rejected at start with a seed
    # error naming the subgraph-internal node — which can only happen if start_run's
    # eager seeding descends into subgraph defs (the top-level seed never sees it).

    # subgraph: file trigger → file-head sink (self-contained: trigger + sink)
    rs = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={
            "name": "file_sg",
            "nodes": {
                "ft":    {"id": "ft",    "type": "v1_file_trigger"},
                "fsink": {"id": "fsink", "type": "v1_file_head_sink",
                          "config": {"number": 1, "name": "col"}},
            },
            "edges": [{"from_node_id": "ft", "from_slot": "default",
                       "to_node_id": "fsink", "to_port": "default"}],
        },
        timeout=10,
    )
    assert rs.status_code == 201, rs.text
    sub = rs.json()
    assert sub["valid"] is True, sub
    sub_id = sub["id"]

    # parent: a single subgraph node (has no file nodes of its own)
    parent = {
        "name": "parent_file_subgraph",
        "nodes": {"sgf": {"id": "sgf", "type": f"base_subgraph.{sub_id}",
                          "config": {"subgraph_id": sub_id}}},
        "edges": [],
    }
    graph_id = _create_graph_payload(parent)

    # No upload → run start rejected at seeding with a 422 naming the inner node.
    r = httpx.post(f"{BASE_URL}/runs/?graph_id={graph_id}", timeout=10)
    assert r.status_code == 422, r.text
    errors = r.json()["detail"]["validation_errors"]
    assert any("ft" in e and "no file has been uploaded" in e for e in errors), errors


TEST_FILES_DIR = Path(__file__).parent / "test-files"


def _upload_file(graph_id: str, node_id: str, path: Path, content_type: str) -> dict:
    # Full presign → PUT → complete round-trip against the real store, keyed by
    # (graph_id, node_id). graph_id may be a subgraph id — the router falls back to
    # the subgraph repo. Returns the completed FileRef. The presigned PUT URL points
    # at the PUBLIC S3 endpoint (localhost:9000), so this must run on the host.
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


@skip_if_offline
def test_subgraph_file_filter_pipeline_runs_over_uploaded_file():
    # GREEN path for subgraph file seeding: a real CSV is uploaded to a file node
    # INSIDE a subgraph, seeded at run start, then flows through the file-filter
    # processor and out a file-head sink — end to end on the live stack.
    #
    #   ft (file trigger, uploaded tfile1.csv)
    #     ─► filter (v1_file_filter: keep rows where number > 10)
    #       ─► sink (v1_file_head_sink: print first 5 of the "number" column)
    #
    # tfile1.csv has number = 6..15; threshold 10 keeps {11,12,13,14,15}.

    rs = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={
            "name": "file_filter_sg",
            "nodes": {
                "ft":     {"id": "ft",     "type": "v1_file_trigger"},
                "filter": {"id": "filter", "type": "v1_file_filter",
                           "config": {"column": "number", "threshold": 10}},
                "sink":   {"id": "sink",   "type": "v1_file_head_sink",
                           "config": {"name": "number", "number": 5}},
            },
            "edges": [
                {"from_node_id": "ft",     "from_slot": "default", "to_node_id": "filter", "to_port": "default"},
                {"from_node_id": "filter", "from_slot": "default", "to_node_id": "sink",   "to_port": "default"},
            ],
        },
        timeout=10,
    )
    assert rs.status_code == 201, rs.text
    sub_id = rs.json()["id"]

    # upload the CSV to the subgraph's file node BEFORE running
    fref = _upload_file(sub_id, "ft", TEST_FILES_DIR / "tfile1.csv", "text/csv")
    assert fref["filename"] == "tfile1.csv", fref

    # parent: a single subgraph node (acts as trigger+sink)
    parent = {
        "name": "parent_file_filter",
        "nodes": {"sgf": {"id": "sgf", "type": f"base_subgraph.{sub_id}",
                          "config": {"subgraph_id": sub_id}}},
        "edges": [],
    }
    graph_id = _create_graph_payload(parent)
    workflow_id = _start_run(graph_id)

    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]

    # internal sink output is surfaced under "<subgraph node>.<sink node>"
    result = status.get("result") or {}
    out = result.get("sgf.sink")
    assert out is not None, f"expected subgraph sink output, got: {result}"
    assert out["column"] == "number", out
    kept = {int(line.strip()) for line in out["preview"].splitlines()
            if line.strip().lstrip("-").isdigit()}
    assert kept == {11, 12, 13, 14, 15}, out["preview"]


# ──────────────────────────────────────────────────────────────────────────────
# Map execution — a map node fanning a subgraph_reference out over a collection
# ──────────────────────────────────────────────────────────────────────────────


@skip_if_offline
def test_map_over_subgraph_ref_runs_and_doubles_collection():
    # End-to-end map: a subgraph_reference points at an IntBox->IntBox doubler
    # subgraph; the map node fans it out over the trigger's Collection[IntBox]
    # ([1,2,3]) as parallel child workflows and recomposes the doubled results in
    # order. Exercises the map node "for real" (the builder tests only validate).

    #   ct (Collection[IntBox] [1,2,3]) ─► m.collection
    #   sr (subgraph_reference → doubler) ─► m.subgraph
    #   m.collection ─► cs (collection sink)

    # child subgraph: a lone doubler exposes external in/out "p.default" (IntBox->IntBox)
    rc = httpx.post(
        f"{BASE_URL}/subgraphs/",
        json={"name": "int_doubler", "nodes": {"p": {"id": "p", "type": "v1_int_double"}}, "edges": []},
        timeout=10,
    )
    assert rc.status_code == 201, rc.text
    cb = rc.json()
    assert cb["valid"] is True, cb
    sub_id = cb["id"]

    parent = {
        "name": "map_over_subgraph_ref",
        "nodes": {
            "ct": {"id": "ct", "type": "v1_trigger_2"},                                       # emits Collection[IntBox] [1,2,3]
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": sub_id}},
            "m":  {"id": "m",  "type": "map_node"},
            "cs": {"id": "cs", "type": "v1_int_collection_sink"},
        },
        "edges": [
            {"from_node_id": "ct", "from_slot": "default",    "to_node_id": "m",  "to_port": "collection"},
            {"from_node_id": "sr", "from_slot": "default",    "to_node_id": "m",  "to_port": "subgraph"},
            {"from_node_id": "m",  "from_slot": "collection", "to_node_id": "cs", "to_port": "default"},
        ],
    }
    graph_id = _create_graph_payload(parent)
    workflow_id = _start_run(graph_id)

    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]
    # the collection sink prints the mapped values → each element was doubled, in order
    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["values"] == [2, 4, 6], result["cs"]
