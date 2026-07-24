"""End-to-end tests for the run-logs feature, driven ONLY through the HTTP API.

Exercises two coupled surfaces added with logging:

  • GET /runs/{workflow_id}/events/stream — replays a settled run's Temporal history
    as SSE and, as a side effect, BACKFILLS the ChildRun cache for every child-workflow
    event it observes. Accepts a top-level run *or* a known child id (drill-down into a
    nested subgraph); a grandchild backfilled while streaming a child inherits that
    child's root_workflow_id.
  • /child-runs/* — read/delete that cache: parent/{id} (one drill-down level),
    subgraph/{id} (library view across parents), {child_id}, and the delete endpoints.

Both fixtures REUSE the doubly-nested map shapes already built for the user-node
pipeline tests, so the interesting thing under test is the *log tree*, not the compute:

  2-level (test_user_nested_map_pipeline):   map ─► MID ─(base_subgraph)─► INNER
      root ─► {map children run MID} ─► {each spawns one grandchild running INNER}
  3-level (test_user_deep_nested_map_pipeline): map ─► L1 ─► L2 ─► INNER
      root ─► {map children run L1} ─► {grandchild L2} ─► {great-grandchild INNER}

The 3-level case is what proves root_workflow_id threads correctly TWO drill-downs deep.

Assertions are deliberately SUBSET checks on the map fan-out (item_index {0,1,2},
subgraph_id) rather than exact child counts — so they don't depend on whether the
subgraph_reference node also records a row.

Needs the full stack up (`make up`, sandbox image built). Skips if the app is unreachable.
"""
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _u(prefix: str) -> str:
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── user node bodies (run inside the sandbox), same as the user-node map tests ──
COLLECTION_TRIGGER_CODE = (
    "def run(configs):\n"
    "    return {'default': {'items': [{'value': 1}, {'value': 2}, {'value': 3}]}}\n"
)
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'doubled': vals, 'total': sum(vals)}\n"
)

COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def _make_user_nodes(c) -> tuple[str, str, str]:
    """Create the trigger / doubler / sink user nodes (each with its own contract).
    Returns their type ids (trg_n, dbl_n, sink_n)."""
    trg_c, dbl_c, sink_c = _u("LogTrigC"), _u("LogDblC"), _u("LogSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": dbl_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, dbl_n, sink_n = _u("coll_trigger"), _u("intbox_doubler"), _u("coll_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": COLLECTION_TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dbl_n,  "type": "Processor", "contract": dbl_c,  "code_submission": DOUBLE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": COLLECTION_SINK_CODE})["valid"]
    return trg_n, dbl_n, sink_n


def _make_map_graph(c, *, mapped_subgraph_id: str, trg_n: str, sink_n: str) -> str:
    """The common driver graph: user trigger ─► map ◄─ subgraph_reference(mapped);
    map ─► user sink. Returns the created graph id."""
    graph = {
        "name": _u("user_nested_map_logs"),
        "nodes": {
            "ct": {"id": "ct", "type": trg_n},
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": mapped_subgraph_id}},
            "m":  {"id": "m",  "type": "map_node"},
            "cs": {"id": "cs", "type": sink_n},
        },
        "edges": [
            {"from_node_id": "ct", "from_slot": "default",    "to_node_id": "m",  "to_port": "collection"},
            {"from_node_id": "sr", "from_slot": "default",    "to_node_id": "m",  "to_port": "subgraph"},
            {"from_node_id": "m",  "from_slot": "collection", "to_node_id": "cs", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"]


def _map_children(rows: list[dict]) -> list[dict]:
    """The map fan-out rows (item_index set), sorted by index — subgraphRef children
    (item_index None) are filtered out so subset checks don't depend on them."""
    return sorted((r for r in rows if r["item_index"] is not None), key=lambda r: r["item_index"])


# ─────────────────────────────────────────────────────────────────────────────
def test_child_run_logs_2_level_nested_map(c):
    """map ─► MID ─(base_subgraph)─► INNER. Stream root → map children (running MID)
    backfill; drill into each → one grandchild running INNER, root inherited."""
    trg_n, dbl_n, sink_n = _make_user_nodes(c)

    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    mid = _post(c, "/subgraphs/", {"name": _u("mid_wrapper"),
                                   "nodes": {"ns": {"id": "ns", "type": "base_subgraph",
                                                    "config": {"subgraph_id": inner_id}}}, "edges": []})
    assert mid["valid"] is True, mid
    mid_id = mid["id"]

    graph_id = _make_map_graph(c, mapped_subgraph_id=mid_id, trg_n=trg_n, sink_n=sink_n)
    root = live.start_run(graph_id)
    status = live.poll_for_phase(root, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("cs", {}).get("doubled") == [2, 4, 6], status

    # 1) streaming the root backfills its immediate children (the map fan-out) ──────
    root_events = live.stream_events(root)
    assert root_events, "root event stream was empty"

    children = live.list_child_runs(root)
    mapped = _map_children(children)
    assert {r["item_index"] for r in mapped} >= {0, 1, 2}, mapped
    assert all(r["subgraph_id"] == mid_id for r in mapped), mapped
    assert all(r["root_workflow_id"] == root for r in mapped), mapped
    assert all(r["parent_workflow_id"] == root for r in mapped), mapped

    # 2) library view: MID's runs across all parents include these map children ─────
    mid_runs = live.list_subgraph_runs(mid_id)
    mid_ids = {r["child_workflow_id"] for r in mid_runs}
    assert {r["child_workflow_id"] for r in mapped} <= mid_ids, (mapped, mid_runs)
    assert all(r["subgraph_id"] == mid_id for r in mid_runs), mid_runs

    # 3) drill down into each map child → one grandchild running INNER, root inherited
    grandchildren = []
    for child in mapped:
        cid = child["child_workflow_id"]
        live.stream_events(cid)                       # backfills this child's children
        gk = live.list_child_runs(cid)
        assert gk, f"no grandchildren backfilled for map child {cid}"
        for g in gk:
            assert g["subgraph_id"] == inner_id, g
            assert g["parent_workflow_id"] == cid, g
            assert g["root_workflow_id"] == root, g   # inherited from the child row
            assert g["item_index"] is None, g         # plain subgraphRef, not a map element
        grandchildren.extend(gk)

    # INNER's library view now lists one run per map element ─────────────────────────
    inner_runs = live.list_subgraph_runs(inner_id)
    assert {g["child_workflow_id"] for g in grandchildren} <= {r["child_workflow_id"] for r in inner_runs}

    # get one grandchild directly ───────────────────────────────────────────────────
    one = grandchildren[0]["child_workflow_id"]
    got = live.get_child_run(one)
    assert got.status_code == 200, got.text
    assert got.json()["root_workflow_id"] == root

    # 4) delete a single child, then the whole subtree ──────────────────────────────
    assert live.delete_child_run(one).json() == {"deleted": 1}
    assert live.get_child_run(one).status_code == 404

    deleted = live.delete_child_subtree(root)["deleted"]
    assert deleted >= len(mapped)                     # remaining descendants dropped
    assert live.list_child_runs(root) == []
    assert live.list_child_runs(mapped[0]["child_workflow_id"]) == []


# ─────────────────────────────────────────────────────────────────────────────
def test_child_run_logs_3_level_deep_map(c):
    """map ─► L1 ─► L2 ─► INNER. Two drill-downs deep; the great-grandchild running
    INNER must still carry the top-level run as its root_workflow_id."""
    trg_n, dbl_n, sink_n = _make_user_nodes(c)

    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    l2 = _post(c, "/subgraphs/", {"name": _u("l2_wrapper"),
                                  "nodes": {"n2": {"id": "n2", "type": f"base_subgraph.{inner_id}",
                                                   "config": {"subgraph_id": inner_id}}}, "edges": []})
    assert l2["valid"] is True, l2
    l2_id = l2["id"]

    l1 = _post(c, "/subgraphs/", {"name": _u("l1_wrapper"),
                                  "nodes": {"n1": {"id": "n1", "type": f"base_subgraph.{l2_id}",
                                                   "config": {"subgraph_id": l2_id}}}, "edges": []})
    assert l1["valid"] is True, l1
    l1_id = l1["id"]

    graph_id = _make_map_graph(c, mapped_subgraph_id=l1_id, trg_n=trg_n, sink_n=sink_n)
    root = live.start_run(graph_id)
    status = live.poll_for_phase(root, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("cs", {}).get("doubled") == [2, 4, 6], status

    # root → map children run L1 ─────────────────────────────────────────────────────
    live.stream_events(root)
    mapped = _map_children(live.list_child_runs(root))
    assert {r["item_index"] for r in mapped} >= {0, 1, 2}, mapped
    assert all(r["subgraph_id"] == l1_id and r["root_workflow_id"] == root for r in mapped), mapped

    # drill 1: a map child → grandchild runs L2 ──────────────────────────────────────
    child_id = mapped[0]["child_workflow_id"]
    live.stream_events(child_id)
    grand = live.list_child_runs(child_id)
    assert grand, f"no grandchild backfilled for {child_id}"
    g = grand[0]
    assert g["subgraph_id"] == l2_id, g
    assert g["parent_workflow_id"] == child_id, g
    assert g["root_workflow_id"] == root, g           # inherited one level

    # drill 2: the grandchild → great-grandchild runs INNER, STILL rooted at `root` ──
    g_id = g["child_workflow_id"]
    live.stream_events(g_id)
    great = live.list_child_runs(g_id)
    assert great, f"no great-grandchild backfilled for {g_id}"
    gg = great[0]
    assert gg["subgraph_id"] == inner_id, gg
    assert gg["parent_workflow_id"] == g_id, gg
    assert gg["root_workflow_id"] == root, gg         # inherited TWO levels deep — the point

    # the whole tree drops from a single root delete ─────────────────────────────────
    live.delete_child_subtree(root)
    assert live.list_child_runs(root) == []
    assert live.list_child_runs(child_id) == []
    assert live.list_child_runs(g_id) == []
