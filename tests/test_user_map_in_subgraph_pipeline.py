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

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

# Kept local: a Collection[IntBox]->Collection[IntBox] passthrough that lives INSIDE
# the embedded subgraph, on the collection boundary (not part of the shared catalog).
IDENTITY_CODE = "def run(default, configs):\n    return {'default': default}\n"
COLL_INTBOX = live.COLL_INTBOX


def test_user_map_inside_subgraph_doubles_collection_to_completion(c, coll_trigger, intbox_doubler, coll_sink):
    # trigger/doubler/sink come from the shared session catalog (conftest); the
    # collection passthrough `idn` is this test's own.
    idn_c = live.ensure(c, "/contracts/", {"name": "shared_CollPassthroughC",
                                           "input_ports": {"default": COLL_INTBOX},
                                           "output_slots": {"default": COLL_INTBOX}, "config_schema": None})
    idn_n = live.ensure(c, "/nodes/", {"name": "shared_coll_passthrough", "type": "Processor",
                                       "contract": idn_c, "code_submission": IDENTITY_CODE})

    # ── INNER: lone user doubler → external "p.default" (IntBox) — the map processor ──
    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": intbox_doubler}}, "edges": []})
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
            "ct": {"id": "ct", "type": coll_trigger},
            "sg": {"id": "sg", "type": f"base_subgraph.{outer_id}", "config": {"subgraph_id": outer_id}},
            "cs": {"id": "cs", "type": coll_sink},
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
