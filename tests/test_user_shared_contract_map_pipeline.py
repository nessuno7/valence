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


COLLECTION_TRIGGER_CODE = (
    "def run(configs):\n"
    "    return {'default': {'items': [{'value': 1}, {'value': 2}, {'value': 3}]}}\n"
)
DOUBLE_CODE  = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
PLUS10_CODE  = "def run(default, configs):\n    return {'default': {'value': default['value'] + 10}}\n"
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'mapped': vals, 'total': sum(vals)}\n"
)

COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def test_user_map_two_nodes_sharing_one_contract_to_completion(c):
    # ── contracts: ONE shared IntBox->IntBox contract for both processor nodes ──
    trg_c, shared_c, sink_c = _u("ShTrigC"), _u("ShSharedC"), _u("ShSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    # the SHARED contract — referenced by BOTH dblA and addB below.
    assert _post(c, "/contracts/", {"name": shared_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes: two DISTINCT user node types, SAME contract, different code ─────
    trg_n, dblA_n, addB_n, sink_n = _u("coll_trigger"), _u("intbox_double"), _u("intbox_plus10"), _u("coll_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,    "code_submission": COLLECTION_TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dblA_n, "type": "Processor", "contract": shared_c, "code_submission": DOUBLE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": addB_n, "type": "Processor", "contract": shared_c, "code_submission": PLUS10_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c,   "code_submission": COLLECTION_SINK_CODE})["valid"]

    # ── PROC: A(dblA) ─► B(addB), external-in "A.default", external-out "B.default" ──
    proc = _post(c, "/subgraphs/", {
        "name": _u("shared_contract_proc"),
        "nodes": {
            "A": {"id": "A", "type": dblA_n},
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
            "ct": {"id": "ct", "type": trg_n},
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
