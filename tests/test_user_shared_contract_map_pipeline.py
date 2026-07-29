"""End-to-end user-node MAP whose processor holds TWO user nodes SHARING one contract.

Targets the exact branch that caused the earlier contract bug in _node_slice:

    if prev_contracts is not None and node["contract"] in prev_contracts:
        return node, None, {}          # node registered, contract deliberately NOT re-added

The mapped processor subgraph chains two DISTINCT user nodes (`dblA` ×2, then `addB` +10)
that reference the SAME contract (IntBox->IntBox). When subsets_registering slices the
first, it adds the shared contract to contract_subset; slicing the second takes the
skip branch above — the second node still lands in node_subset, but its contract is
intentionally not re-collected (it's already there). This is the only test that
exercises "node added, contract deliberately skipped"; if that branch mis-handled the
slice, the map's child would fail to resolve the second node.

Assert BOTH nodes ran on every element: x -> (x*2) -> (x*2 + 10).
[1,2,3] -> [12, 14, 16], total 42.

    ct (user Trigger) () -> Collection[IntBox] [1,2,3]  ─► m.collection
    sr (subgraph_reference → PROC)                      ─► m.subgraph
    m  (map_node)  applies PROC per element             ─► cs.default
    cs (user sink) -> {mapped:list, total:int}

    PROC subgraph:  A(dblA) ─► B(addB)   external-in "A.default", external-out "B.default"

Needs the full stack up (`make up`, sandbox image built). Skips if the app is unreachable.
"""

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

# Kept local: this test's sink surfaces the mapped values under a distinct `mapped`
# key (the shared-catalog sink uses `doubled`), plus a +10 processor.
PLUS10_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] + 10}}\n"
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'mapped': vals, 'total': sum(vals)}\n"
)


def test_user_map_two_nodes_sharing_one_contract_to_completion(
    c, coll_trigger, intbox_doubler, intbox_proc_contract, coll_sink_contract
):
    # dblA is the shared-catalog doubler; addB is a +10 processor on the SAME
    # (catalog) IntBox->IntBox contract — the two-nodes-sharing-one-contract case.
    addB_n = live.ensure(c, "/nodes/", {"name": "shared_intbox_plus10", "type": "Processor",
                                        "contract": intbox_proc_contract, "code_submission": PLUS10_CODE})
    sink_n = live.ensure(c, "/nodes/", {"name": "shared_coll_mapped_sink", "type": "Sink",
                                        "contract": coll_sink_contract, "code_submission": COLLECTION_SINK_CODE})

    # ── PROC: A(dblA) ─► B(addB), external-in "A.default", external-out "B.default" ──
    proc = _post(c, "/subgraphs/", {
        "name": _u("shared_contract_proc"),
        "nodes": {
            "A": {"id": "A", "type": intbox_doubler},
            "B": {"id": "B", "type": addB_n},
        },
        "edges": [
            {"from_node_id": "A", "from_slot": "default", "to_node_id": "B", "to_port": "default"},
        ],
    })
    assert proc["valid"] is True, proc
    proc_id = proc["id"]

    # ── graph: user trigger ─► map ◄─ subgraph_reference(PROC); map ─► user sink ──
    graph = {
        "name": _u("user_shared_contract_map_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": coll_trigger},
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": proc_id}},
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

    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # Both nodes must have run per element: x*2 then +10.
    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["mapped"] == [12, 14, 16], result["cs"]
    assert result["cs"]["total"] == 42, result["cs"]
