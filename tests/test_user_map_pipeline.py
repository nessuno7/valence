"""End-to-end user-node MAP pipeline, driven ONLY through the HTTP API.

The "quarto" user-node workflow: a MAP node fanning a user-defined per-element
processor (wrapped in a subgraph) out over a user-defined collection trigger, into
a user-defined collection sink. Every node's body runs in the REAL Docker sandbox,
so this is the map path exercised entirely with USER nodes — the dev-node twin lives
in test_workflow_integration.test_map_over_subgraph_ref_runs_and_doubles_collection.

Pipeline:
  ct (user Trigger)  ()                    -> Collection[IntBox] [1,2,3]
    ─► m.collection
  sr (subgraph_reference → doubler subgraph) ─► m.subgraph
  m  (map_node)      applies the doubler to every element -> Collection[IntBox] [2,4,6]
    ─► cs.default
  cs (user sink)     (Collection[IntBox])   -> terminal fields {doubled:list, total:int}

The per-element body is a user Processor node `IntBox -> IntBox` that doubles `value`,
wrapped in a lone-node subgraph so its A->A boundary is external "p.default" (IntBox) —
exactly the single-in/single-out shape a subgraph_reference/map requires.

Types: IntBox is the built-in dev schema {value:int}; Collection[IntBox] is referenced
in the user contracts via the container spec {"container":"Collection","arg":"IntBox"},
which resolves to the SAME cached pydantic Collection[IntBox] the map node resolves from
the subgraph boundary — so edge (identity-based) validation lines up. map_node and
subgraph_reference are dev node types referenced by name; only ct/doubler/cs are user
nodes here.

The custom sink is the point of the last assertion: a sink has no graph output slots,
it surfaces named terminal FIELDS out-of-band. We assert both its fields (`doubled` and
`total`) show up under result["cs"] with the right doubled values.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


def test_user_map_pipeline_doubles_collection_to_completion(c, coll_trigger, intbox_doubler, coll_sink):
    # trigger/doubler/sink come from the shared session catalog (conftest); this test
    # only wires them into a subgraph + graph and asserts the mapped result.

    # ── doubler subgraph: a lone user doubler → external in/out "p.default" (IntBox) ──
    sub = _post(c, "/subgraphs/", {"name": _u("user_int_doubler"),
                                   "nodes": {"p": {"id": "p", "type": intbox_doubler}}, "edges": []})
    assert sub["valid"] is True, sub
    sub_id = sub["id"]

    # ── graph: user trigger ─► map ◄─ subgraph_reference(doubler); map ─► user sink ──
    graph = {
        "name": _u("user_map_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": coll_trigger},                                          # Collection[IntBox] [1,2,3]
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": sub_id}},
            "m":  {"id": "m",  "type": "map_node"},
            "cs": {"id": "cs", "type": coll_sink},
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

    # The map fanned the doubler over [1,2,3] → [2,4,6]. The custom sink has no graph
    # output slot; it surfaces named terminal FIELDS — assert both show up correctly.
    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["doubled"] == [2, 4, 6], result["cs"]
    assert result["cs"]["total"] == 12, result["cs"]
