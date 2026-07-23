"""End-to-end user-node MAP-INSIDE-A-SUBGRAPH pipeline, driven ONLY through the HTTP API.

Inverse nesting of test_user_nested_map_pipeline: instead of a map over a subgraph that
nests another subgraph, here the MAP lives *inside* a subgraph, and that subgraph is
embedded in the main graph via a base_subgraph node. Every data-plane node (trigger,
the in-subgraph collection passthrough, the per-element doubler, the sink) is a
user-created sandbox node — only the structural map_node / subgraph_reference /
base_subgraph wrappers are dev types (they have no user equivalent).

    ct (user Trigger)  ()                     -> Collection[IntBox] [1,2,3]
      ─► sg."idn.default"
    sg (base_subgraph → OUTER subgraph)       runs a map internally -> Collection[IntBox] [2,4,6]
      ─► cs.default
    cs (user sink)     (Collection[IntBox])   -> {doubled:list, total:int}

    OUTER subgraph (embedded via base_subgraph — note it holds a USER node, `idn`):
        idn (user Collection->Collection passthrough)  external-in "idn.default" ─► m.collection
        sr  (subgraph_reference → INNER)               ─► m.subgraph
        m   (map_node)   maps INNER over the collection; output slot "m.collection" is external-out
    INNER subgraph = one node `p` : user doubler dbl_n (external IntBox->IntBox) — the map processor

So the run slices user node types at THREE places: the main graph slices for `sg`
(subsets_registering over OUTER — must pick up `idn` directly AND recurse through `sr`
into INNER for `dbl_n`), then the OUTER child slices again for its own map node. If any
slice drops a user type, a child SubgraphExecutor's _node_slice does `self.nodes[<type>]`
→ KeyError and the run fails.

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


# ── the four user node bodies (all run inside the sandbox) ────────────────────
COLLECTION_TRIGGER_CODE = (
    "def run(configs):\n"
    "    return {'default': {'items': [{'value': 1}, {'value': 2}, {'value': 3}]}}\n"
)
# passthrough that lives INSIDE the embedded subgraph, on the collection boundary.
IDENTITY_CODE = "def run(default, configs):\n    return {'default': default}\n"
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'doubled': vals, 'total': sum(vals)}\n"
)

COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def test_user_map_inside_subgraph_doubles_collection_to_completion(c):
    # ── contracts ─────────────────────────────────────────────────────────────
    trg_c, idn_c, dbl_c, sink_c = _u("MisTrigC"), _u("MisIdnC"), _u("MisDblC"), _u("MisSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    # collection passthrough: Collection[IntBox] -> Collection[IntBox]
    assert _post(c, "/contracts/", {"name": idn_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": dbl_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes (each carries its own sandbox code) ─────────────────────────────
    trg_n, idn_n, dbl_n, sink_n = _u("coll_trigger"), _u("coll_passthrough"), _u("intbox_doubler"), _u("coll_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": COLLECTION_TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": idn_n,  "type": "Processor", "contract": idn_c,  "code_submission": IDENTITY_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dbl_n,  "type": "Processor", "contract": dbl_c,  "code_submission": DOUBLE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": COLLECTION_SINK_CODE})["valid"]

    # ── INNER: lone user doubler → external "p.default" (IntBox) — the map processor ──
    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    # ── OUTER: user passthrough ─► map ◄─ subgraph_reference(INNER) ───────────
    # idn's input is the external boundary "idn.default"; the map's output slot
    # "m.collection" is the external output boundary.
    outer = _post(c, "/subgraphs/", {
        "name": _u("outer_with_map"),
        "nodes": {
            "idn": {"id": "idn", "type": idn_n},
            "sr":  {"id": "sr",  "type": "subgraph_reference", "config": {"subgraph_id": inner_id}},
            "m":   {"id": "m",   "type": "map_node"},
        },
        "edges": [
            {"from_node_id": "idn", "from_slot": "default", "to_node_id": "m", "to_port": "collection"},
            {"from_node_id": "sr",  "from_slot": "default", "to_node_id": "m", "to_port": "subgraph"},
        ],
    })
    assert outer["valid"] is True, outer
    outer_id = outer["id"]

    # ── main graph: user trigger ─► base_subgraph(OUTER) ─► user sink ─────────
    graph = {
        "name": _u("user_map_in_subgraph_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": trg_n},
            "sg": {"id": "sg", "type": f"base_subgraph.{outer_id}", "config": {"subgraph_id": outer_id}},
            "cs": {"id": "cs", "type": sink_n},
        },
        "edges": [
            {"from_node_id": "ct", "from_slot": "default",      "to_node_id": "sg", "to_port": "idn.default"},
            {"from_node_id": "sg", "from_slot": "m.collection", "to_node_id": "cs", "to_port": "default"},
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
