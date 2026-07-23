"""End-to-end user-node MAP-over-NESTED-subgraph pipeline, driven ONLY through the HTTP API.

Same shape as test_user_map_pipeline, but the mapped processor is a subgraph that
does NOT contain the user node directly — it contains a `base_subgraph` node that
wraps a *deeper* subgraph holding the real doubler. That extra layer is the whole
point: it forces BaseExecutor.subsets_registering to recurse into a nested subgraph
to collect the doubler's user node type into the slice handed to the map's children.

    ct (user Trigger)  ()                         -> Collection[IntBox] [1,2,3]
      ─► m.collection
    sr (subgraph_reference → MID subgraph)        ─► m.subgraph
    m  (map_node)   applies MID to every element  -> Collection[IntBox] [2,4,6]
      ─► cs.default
    cs (user sink)  (Collection[IntBox])          -> {doubled:list, total:int}

    MID subgraph   = one node `ns` : base_subgraph → INNER   (external IntBox->IntBox)
    INNER subgraph = one node `p`  : user doubler dbl_n      (external IntBox->IntBox)

The user doubler type `dbl_n` lives TWO subgraph levels below the map. It reaches the
map's per-element child workflows ONLY if subsets_registering recurses through the
base_subgraph node in MID down into INNER and registers dbl_n. If the recursion is
broken, `dbl_n` is absent from the sliced nodes_dict the child receives and the child
SubgraphExecutor's _node_slice does `self.nodes[dbl_n]` → KeyError → the run fails.

So this is the regression guard for the nested branch of subsets_registering: it goes
green only when the recursion actually collects deeply-nested user node types.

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


# ── the three user node bodies (run inside the sandbox) ───────────────────────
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

# Collection[IntBox] as a contract type spec.
COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def test_user_map_over_nested_subgraph_doubles_collection_to_completion(c):
    # ── contracts (IntBox is a built-in dev schema; no user schemas needed) ────
    trg_c, dbl_c, sink_c = _u("NestTrigC"), _u("NestDblC"), _u("NestSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": dbl_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes (each carries its own sandbox code) ─────────────────────────────
    trg_n, dbl_n, sink_n = _u("coll_trigger"), _u("intbox_doubler"), _u("coll_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": COLLECTION_TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dbl_n,  "type": "Processor", "contract": dbl_c,  "code_submission": DOUBLE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": COLLECTION_SINK_CODE})["valid"]

    # ── INNER: a lone user doubler → external in/out "p.default" (IntBox) ──────
    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    # ── MID: a lone base_subgraph node wrapping INNER → external in/out "ns.default" ──
    # The base_subgraph node is what makes subsets_registering recurse: its type is a
    # dev node, but it carries a nested subgraph whose user types must be collected.
    mid = _post(c, "/subgraphs/", {"name": _u("mid_wrapper"),
                                   "nodes": {"ns": {"id": "ns", "type": "base_subgraph",
                                                    "config": {"subgraph_id": inner_id}}},
                                   "edges": []})
    assert mid["valid"] is True, mid
    mid_id = mid["id"]

    # ── graph: user trigger ─► map ◄─ subgraph_reference(MID); map ─► user sink ──
    graph = {
        "name": _u("user_nested_map_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": trg_n},
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": mid_id}},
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

    # ── run it and wait for completion ────────────────────────────────────────
    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["doubled"] == [2, 4, 6], result["cs"]
    assert result["cs"]["total"] == 12, result["cs"]
