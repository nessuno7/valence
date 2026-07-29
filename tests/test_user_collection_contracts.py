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


from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


def _coll_contract_pair(c, name: str, elem_spec) -> tuple[str, str]:
    """Register the ({} -> Collection[elem_spec]) trigger contract and the
    (Collection[elem_spec] -> ∅) sink contract for a USER element schema. The
    Collection[IntBox] pair already lives in the shared catalog — use the
    map_trigger_contract / coll_sink_contract fixtures for that, not this."""
    coll = {"container": "Collection", "arg": elem_spec}
    trg_c = live.ensure(c, "/contracts/", {"name": f"shared_{name}TrgC", "input_ports": {},
                                           "output_slots": {"default": coll}, "config_schema": None})
    sink_c = live.ensure(c, "/contracts/", {"name": f"shared_{name}SinkC",
                                            "input_ports": {"default": coll},
                                            "output_slots": {}, "config_schema": None})
    return trg_c, sink_c


def _run_trigger_sink(c, name: str, trg_c: str, sink_c: str,
                      trigger_code: str, sink_code: str) -> dict:
    """Build + run a trigger -> sink pipeline over the given contract pair. The trigger
    and sink nodes are stable-named (keyed by `name`), created once and reused; only the
    graph is per-run. Returns the terminal result dict for the sink node id 's'."""
    trg_n = live.ensure(c, "/nodes/", {"name": f"shared_{name}_trigger", "type": "Trigger",
                                       "contract": trg_c, "code_submission": trigger_code})
    sink_n = live.ensure(c, "/nodes/", {"name": f"shared_{name}_sink", "type": "Sink",
                                        "contract": sink_c, "code_submission": sink_code})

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


def test_empty_collection_walks_to_zero(c, map_trigger_contract, coll_sink_contract):
    # Collection[IntBox] with NO elements: the walk must handle {items: []} and the sink
    # sees an empty list. The Collection[IntBox] contracts are the shared catalog pair.
    trigger = "def run(configs):\n    return {'default': {'items': []}}\n"
    sink = ("def run(default, configs):\n"
            "    vals = [b['value'] for b in default['items']]\n"
            "    return {'total': sum(vals), 'n': len(vals)}\n")
    out = _run_trigger_sink(c, "empty", map_trigger_contract, coll_sink_contract, trigger, sink)
    assert out["n"] == 0, out
    assert out["total"] == 0, out


def test_collection_over_user_schema(c):
    # Collection over a USER schema (not the built-in IntBox): the container arg must
    # resolve through the user-schema cache and identity-match across the edge.
    money = live.ensure(c, "/schemas/", {"name": "shared_Money", "fields": {"amount": "int"}})

    trigger = ("def run(configs):\n"
               "    return {'default': {'items': [{'amount': 10}, {'amount': 20}, {'amount': 5}]}}\n")
    sink = ("def run(default, configs):\n"
            "    return {'total': sum(m['amount'] for m in default['items'])}\n")
    out = _run_trigger_sink(c, "money", *_coll_contract_pair(c, "money", money), trigger, sink)
    assert out["total"] == 35, out


def test_collection_of_nested_user_schema(c):
    # Collection of a schema that ITSELF holds a Collection — Collection[Bag],
    # Bag = {items: Collection[IntBox]}. A deep container walk over a user schema.
    bag = live.ensure(c, "/schemas/", {"name": "shared_Bag",
                                       "fields": {"items": {"container": "Collection", "arg": "IntBox"}}})

    # Collection[Bag] value: outer .items is a list of Bags; each Bag's .items is a
    # Collection[IntBox] (its own .items is the list of boxes).
    trigger = ("def run(configs):\n"
               "    return {'default': {'items': ["
               "{'items': {'items': [{'value': 1}, {'value': 2}]}}, "
               "{'items': {'items': [{'value': 3}]}}]}}\n")
    sink = ("def run(default, configs):\n"
            "    total = sum(box['value'] for bag in default['items'] for box in bag['items']['items'])\n"
            "    return {'total': total}\n")
    out = _run_trigger_sink(c, "bag", *_coll_contract_pair(c, "bag", bag), trigger, sink)
    assert out["total"] == 6, out
