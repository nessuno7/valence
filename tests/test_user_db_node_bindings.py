"""User-node `binding_kinds` carry-through, driven ONLY through the HTTP API.

Guards the runtime path that build_node (materialize.py) copies a user node's declared
`binding_kinds` into the frozen node class. The base `Database` type declares NO
binding_kinds (aliases are user-chosen), so if that copy is dropped the node runs with
`self.binding_kinds == {}` and every run fails with
`param code returned db alias '…', which is not a declared 'db' binding; expected one of []`.
The existing `test_double_db_bind` only exercises the *dev* ProcessorDbQueryNode via the
builder — never a live user node through node_runner's build_node — so this file pins the
user path end to end.

A user Database node declaring exactly one binding {"inventory":"db"} (check_structure-VALID
— a Database node must declare exactly one 'db' binding), bound to Inventory Prod, whose code
targets that alias. It completes only if build_node kept the binding_kinds entry AND
get_resources("inventory") resolved to Inventory Prod. If the freeze dropped binding_kinds,
self.binding_kinds == {} and the alias check fails loudly with "expected one of []".

The node MUST be valid: build_nodes drops check_structure-invalid nodes from the runnable
catalog (they stay in the DB and show flagged in the palette, but a graph can't resolve
them), so an invalid Database node can no longer be exercised through a live run.

Requires the full stack up (`make up`) AND the demo DBs seeded (`make seed-all`), which
registers the MySQL "Inventory Prod" connection. Skips otherwise.
"""
import json
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline

INVENTORY_BINDING_NAME = "Inventory Prod"  # mysql, seeded by scripts/start_test_db.sh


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


@pytest.fixture(scope="module")
def conn_ids(c) -> dict[str, str]:
    """{name: id} for the seeded db connections, or skip if Inventory Prod is missing
    (i.e. `make seed-all` hasn't run)."""
    r = c.get("/resources/db-connections")
    assert r.status_code == 200, r.text
    by_name = {row["name"]: row["id"] for row in r.json()}
    if INVENTORY_BINDING_NAME not in by_name:
        pytest.skip(f"db binding {INVENTORY_BINDING_NAME!r} not registered — run `make seed-all`")
    return by_name


# ── node bodies (run inside the sandbox) ──────────────────────────────────────
# trigger: no input/config → emit the item name the db node filters on.
TRIGGER_CODE = "def run(configs):\n    return {'default': {'sentence': 'bolts'}}\n"
# db node: returns ONLY the alias / bindparam mapping / output spec — the Database base
# type runs the SQL. Targets the SECOND declared alias ('inventory') on purpose, so a
# dropped or truncated binding_kinds dict would fail the alias check.
DB_CODE_INVENTORY = (
    "def run(inventory, configs):\n"
    "    return {\n"
    "        'alias': 'inventory',\n"
    "        'params': {'item': 'inventory.sentence'},\n"
    "        'output': {'type': 'base', 'field': 'value'},\n"
    "    }\n"
)
# sink: terminal — surface the queried quantity.
SINK_CODE = "def run(default, configs):\n    return {'count': default['value']}\n"

# Inventory row ('north','bolts',1200) → the query below returns 1200.
INVENTORY_QUERY = "SELECT quantity FROM inventory WHERE item = :item"


def _build_common(c, qcfg_name: str) -> dict:
    """Shared schema + contracts + trigger/sink nodes. Returns the names a test needs to
    add its own db node and graph. The db contract's input port is 'inventory' so the
    sandboxed code receives `inventory` as its first arg."""
    assert _post(c, "/schemas/", {"name": qcfg_name, "fields": {"query": "str"}})["valid"]
    trg_c, db_c, sink_c = _u("TrigC"), _u("DbC"), _u("SinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": "SingleString"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": db_c, "input_ports": {"inventory": "SingleString"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": qcfg_name})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, sink_n = _u("str_trigger"), _u("count_sink")
    assert _post(c, "/nodes/", {"name": trg_n, "type": "Trigger", "contract": trg_c,
                                "code_submission": TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink", "contract": sink_c,
                                "code_submission": SINK_CODE})["valid"]
    return {"db_c": db_c, "trg_n": trg_n, "sink_n": sink_n}


def _graph(c, common: dict, db_n: str, bindings: dict) -> str:
    graph = {
        "name": _u("db_bindings_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": common["trg_n"]},
            "db": {"id": "db", "type": db_n,
                   "config": {"query": INVENTORY_QUERY},
                   "bindings": bindings},
            "sink": {"id": "sink", "type": common["sink_n"]},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "db", "to_port": "inventory"},
            {"from_node_id": "db", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"]


def test_single_binding_alias_resolves(c, conn_ids):
    common = _build_common(c, _u("dbqcfg"))

    # Exactly one 'db' binding → check_structure-VALID, so the node lands in the runnable
    # catalog and the graph can resolve it. Its code targets the 'inventory' alias, so the
    # run completes only if build_node carried the declared binding_kinds into the frozen
    # class; if it dropped them, self.binding_kinds == {} and the alias check fails loudly.
    node = _post(c, "/nodes/", {"name": _u("inv_bind_query"), "type": "Database",
                                "contract": common["db_c"],
                                "bindings_kinds": {"inventory": "db"},
                                "code_submission": DB_CODE_INVENTORY})
    assert node["valid"] is True

    graph_id = _graph(c, common, node["name"], {
        "inventory": {"kind": "db", "alias": "inventory", "id": conn_ids[INVENTORY_BINDING_NAME]},
    })

    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    # 1200 = inventory row ('north','bolts',1200). Reaching it proves the frozen node kept
    # its binding_kinds entry and get_resources('inventory') hit Inventory Prod.
    result = status.get("result") or {}
    assert result.get("sink", {}).get("count") == 1200, json.dumps(status, default=str)
