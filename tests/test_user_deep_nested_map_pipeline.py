"""End-to-end user-node MAP over a 3-LEVEL-DEEP nested subgraph, via the HTTP API.

Extends test_user_nested_map_pipeline by one more nesting layer. The mapped processor
is a subgraph three base_subgraph hops above the user doubler:

    map  ─►  L1  ─(base_subgraph)─►  L2  ─(base_subgraph)─►  INNER  ─►  user doubler dbl_n

subsets_registering accumulates node_subset/contract_subset/schema_subset as it recurses.
Two levels passing shows recursion works once; THREE levels is what proves the shared
accumulators thread all the way down — that a great-great-grandchild leaf (`dbl_n`,
sliced at the deepest level) survives back up into the single slice handed to the map's
per-element children. If the accumulator were re-initialised or dropped at any hop,
`dbl_n` would be missing and a child SubgraphExecutor's _node_slice would KeyError.

    ct (user Trigger)  ()                    -> Collection[IntBox] [1,2,3]
      ─► m.collection
    sr (subgraph_reference → L1) ─► m.subgraph
    m  (map_node)  applies L1 (== INNER doubler, 3 wrappers deep) -> [2,4,6]
      ─► cs.default
    cs (user sink) -> {doubled:list, total:int}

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
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'doubled': vals, 'total': sum(vals)}\n"
)

COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def test_user_map_over_3_level_nested_subgraph_to_completion(c):
    # ── contracts / nodes (all user sandbox nodes) ────────────────────────────
    trg_c, dbl_c, sink_c = _u("DeepTrigC"), _u("DeepDblC"), _u("DeepSinkC")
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

    # ── INNER (deepest): lone user doubler → external "p.default" (IntBox) ─────
    inner = _post(c, "/subgraphs/", {"name": _u("inner_doubler"),
                                     "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert inner["valid"] is True, inner
    inner_id = inner["id"]

    # ── L2: lone base_subgraph → INNER ────────────────────────────────────────
    l2 = _post(c, "/subgraphs/", {"name": _u("l2_wrapper"),
                                  "nodes": {"n2": {"id": "n2", "type": f"base_subgraph.{inner_id}",
                                                   "config": {"subgraph_id": inner_id}}}, "edges": []})
    assert l2["valid"] is True, l2
    l2_id = l2["id"]

    # ── L1: lone base_subgraph → L2 (this is the mapped processor) ────────────
    l1 = _post(c, "/subgraphs/", {"name": _u("l1_wrapper"),
                                  "nodes": {"n1": {"id": "n1", "type": f"base_subgraph.{l2_id}",
                                                   "config": {"subgraph_id": l2_id}}}, "edges": []})
    assert l1["valid"] is True, l1
    l1_id = l1["id"]

    # ── graph: user trigger ─► map ◄─ subgraph_reference(L1); map ─► user sink ──
    graph = {
        "name": _u("user_deep_nested_map_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": trg_n},
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": l1_id}},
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

    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["doubled"] == [2, 4, 6], result["cs"]
    assert result["cs"]["total"] == 12, result["cs"]
