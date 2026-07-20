"""Container-spec contract ports over user schemas, end to end through the HTTP API.

`test_user_map_pipeline` only exercises the happy [1,2,3] map over the built-in IntBox.
This file covers the container-spec schema WALK the memory note flagged — user contracts
whose ports are `{"container":"Collection","arg":...}` once crashed run-start
(workflow_runs.recursive_schema) and the executor (base_executor._schema_closure) with
`TypeError: unhashable type: 'dict'`, because the walkers assumed every port spec was a
bare schema name. Only USER contracts can carry container-typed ports, so the whole class
was invisible until one did.

A plain trigger -> sink pipeline (no map) is enough to drive it: both contracts carry the
same container-typed port, so the run-start + executor walks must descend the container,
and the identity-based edge check must resolve both ends to the SAME cached model.

Three shapes:
  - empty  Collection[IntBox]  ([] -> sink total 0)            — the empty edge of the walk
  - Collection over a USER schema (not built-in IntBox)        — resolve via the user cache
  - Collection of a NESTED user schema (a schema holding a Collection) — a deep walk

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


def _run_trigger_sink(c, name: str, elem_spec, trigger_code: str, sink_code: str) -> dict:
    """Build + run a trigger -> sink pipeline whose shared port is Collection[elem_spec].
    `elem_spec` is the container ARG (a bare schema name, e.g. "IntBox" or a user schema).
    Returns the terminal result dict for the sink node id 's'."""
    coll = {"container": "Collection", "arg": elem_spec}
    trg_c, sink_c = _u(f"{name}TrgC"), _u(f"{name}SinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": coll}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": coll},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, sink_n = _u(f"{name}_trigger"), _u(f"{name}_sink")
    assert _post(c, "/nodes/", {"name": trg_n, "type": "Trigger", "contract": trg_c,
                                "code_submission": trigger_code})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink", "contract": sink_c,
                                "code_submission": sink_code})["valid"]

    graph = {
        "name": _u(f"{name}_pipeline"),
        "nodes": {"trg": {"id": "trg", "type": trg_n}, "s": {"id": "s", "type": sink_n}},
        "edges": [{"from_node_id": "trg", "from_slot": "default", "to_node_id": "s", "to_port": "default"}],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]

    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    assert "s" in result, status
    return result["s"]


def test_empty_collection_walks_to_zero(c):
    # Collection[IntBox] with NO elements: the walk must handle {items: []} and the sink
    # sees an empty list.
    trigger = "def run(configs):\n    return {'default': {'items': []}}\n"
    sink = ("def run(default, configs):\n"
            "    vals = [b['value'] for b in default['items']]\n"
            "    return {'total': sum(vals), 'n': len(vals)}\n")
    out = _run_trigger_sink(c, "empty", "IntBox", trigger, sink)
    assert out["n"] == 0, out
    assert out["total"] == 0, out


def test_collection_over_user_schema(c):
    # Collection over a USER schema (not the built-in IntBox): the container arg must
    # resolve through the user-schema cache and identity-match across the edge.
    money = _u("Money")
    assert _post(c, "/schemas/", {"name": money, "fields": {"amount": "int"}})["valid"]

    trigger = ("def run(configs):\n"
               "    return {'default': {'items': [{'amount': 10}, {'amount': 20}, {'amount': 5}]}}\n")
    sink = ("def run(default, configs):\n"
            "    return {'total': sum(m['amount'] for m in default['items'])}\n")
    out = _run_trigger_sink(c, "money", money, trigger, sink)
    assert out["total"] == 35, out


def test_collection_of_nested_user_schema(c):
    # Collection of a schema that ITSELF holds a Collection — Collection[Bag],
    # Bag = {items: Collection[IntBox]}. A deep container walk over a user schema.
    bag = _u("Bag")
    assert _post(c, "/schemas/", {"name": bag,
                                  "fields": {"items": {"container": "Collection", "arg": "IntBox"}}})["valid"]

    # Collection[Bag] value: outer .items is a list of Bags; each Bag's .items is a
    # Collection[IntBox] (its own .items is the list of boxes).
    trigger = ("def run(configs):\n"
               "    return {'default': {'items': ["
               "{'items': {'items': [{'value': 1}, {'value': 2}]}}, "
               "{'items': {'items': [{'value': 3}]}}]}}\n")
    sink = ("def run(default, configs):\n"
            "    total = sum(box['value'] for bag in default['items'] for box in bag['items']['items'])\n"
            "    return {'total': total}\n")
    out = _run_trigger_sink(c, "bag", bag, trigger, sink)
    assert out["total"] == 6, out
