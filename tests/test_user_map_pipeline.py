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
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ── the three user node bodies (run inside the sandbox) ───────────────────────
# trigger: no input, no config → emit a boxed int collection [1,2,3].
COLLECTION_TRIGGER_CODE = (
    "def run(configs):\n"
    "    return {'default': {'items': [{'value': 1}, {'value': 2}, {'value': 3}]}}\n"
)
# per-element processor: double the boxed int. The map applies this to each IntBox.
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"
# sink: terminal — surface the mapped values and their sum as named fields.
COLLECTION_SINK_CODE = (
    "def run(default, configs):\n"
    "    vals = [box['value'] for box in default['items']]\n"
    "    return {'doubled': vals, 'total': sum(vals)}\n"
)

# Collection[IntBox] as a contract type spec: a Collection container over the built-in
# IntBox dev schema. Resolves to the same cached pydantic Collection[IntBox] the map
# resolves from the doubler subgraph's boundary, so edge identity checks pass.
COLL_INTBOX = {"container": "Collection", "arg": "IntBox"}


def test_user_map_pipeline_doubles_collection_to_completion(c):
    # ── contracts (IntBox is a built-in dev schema; no user schemas needed) ────
    trg_c, dbl_c, sink_c = _u("MapTrigC"), _u("MapDblC"), _u("MapSinkC")
    # trigger: no input/config → emits Collection[IntBox].
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": COLL_INTBOX}, "config_schema": None})["valid"]
    # doubler: single IntBox port → single IntBox slot, no config (an A->A processor).
    assert _post(c, "/contracts/", {"name": dbl_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    # sink: single Collection[IntBox] port, no slots, no config.
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": COLL_INTBOX},
                                    "output_slots": {}, "config_schema": None})["valid"]

    # ── nodes (each carries its own sandbox code) ─────────────────────────────
    trg_n, dbl_n, sink_n = _u("coll_trigger"), _u("intbox_doubler"), _u("coll_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": COLLECTION_TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dbl_n,  "type": "Processor", "contract": dbl_c,  "code_submission": DOUBLE_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": COLLECTION_SINK_CODE})["valid"]

    # ── doubler subgraph: a lone user doubler → external in/out "p.default" (IntBox) ──
    sub = _post(c, "/subgraphs/", {"name": _u("user_int_doubler"),
                                   "nodes": {"p": {"id": "p", "type": dbl_n}}, "edges": []})
    assert sub["valid"] is True, sub
    sub_id = sub["id"]

    # ── graph: user trigger ─► map ◄─ subgraph_reference(doubler); map ─► user sink ──
    graph = {
        "name": _u("user_map_pipeline"),
        "nodes": {
            "ct": {"id": "ct", "type": trg_n},                                                 # Collection[IntBox] [1,2,3]
            "sr": {"id": "sr", "type": "subgraph_reference", "config": {"subgraph_id": sub_id}},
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

    # The map fanned the doubler over [1,2,3] → [2,4,6]. The custom sink has no graph
    # output slot; it surfaces named terminal FIELDS — assert both show up correctly.
    result = status.get("result") or {}
    assert "cs" in result, f"expected collection sink output, got: {result}"
    assert result["cs"]["doubled"] == [2, 4, 6], result["cs"]
    assert result["cs"]["total"] == 12, result["cs"]
