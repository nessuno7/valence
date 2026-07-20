"""User-node `binding_kinds` carry-through, driven ONLY through the HTTP API.

Guards the runtime path that build_node (materialize.py:80-81) copies a user node's
declared `binding_kinds` into the frozen node class. The base `Database` type declares
NO binding_kinds (aliases are user-chosen), so if that copy is dropped the node runs with
`self.binding_kinds == {}` and every run fails with
`param code returned db alias '…', which is not a declared 'db' binding; expected one of []`.
The existing `test_double_db_bind` only exercises the *dev* ProcessorDbQueryNode via the
builder — never a live user node through node_runner's build_node — so this file pins the
user path end to end.

Two cases, both against REAL seeded DBs:

  TWO BINDINGS — a user Database node declaring {"sales":"db","inventory":"db"}, bound to
  Sales Prod + Inventory Prod, whose code targets the SECOND alias. It completes only if
  build_node kept BOTH entries AND get_resources("inventory") resolved to Inventory Prod
  (not Sales Prod). NB: two 'db' bindings is check_structure-INVALID (a Database node must
  declare exactly one), so create returns valid=False — but the row is saved regardless and
  the graph/run don't re-gate on it, so it still runs. That's the point: the multi-entry
  binding_kinds survives the freeze and each alias scopes to the right connection.

  EMPTY binding_kinds — a Database node created WITHOUT bindings_kinds. self.binding_kinds
  stays {} (correctly, since none were declared), so the code's alias matches nothing and
  the run fails loudly with the exact "expected one of []" message the bug once produced by
  accident — here it's the legitimate fail-loud path.

Requires the full stack up (`make up`) AND the demo DBs seeded (`make seed-all`), which
registers the Postgres "Sales Prod" + MySQL "Inventory Prod" connections. Skips otherwise.
"""
import json
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline

SALES_BINDING_NAME = "Sales Prod"          # postgres, seeded by scripts/start_test_db.sh
INVENTORY_BINDING_NAME = "Inventory Prod"  # mysql,    seeded by scripts/start_test_db.sh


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
    """{name: id} for the two seeded db connections, or skip if either is missing
    (i.e. `make seed-all` hasn't run)."""
    r = c.get("/resources/db-connections")
    assert r.status_code == 200, r.text
    by_name = {row["name"]: row["id"] for row in r.json()}
    for name in (SALES_BINDING_NAME, INVENTORY_BINDING_NAME):
        if name not in by_name:
            pytest.skip(f"db binding {name!r} not registered — run `make seed-all`")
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


def test_two_bindings_second_alias_resolves(c, conn_ids):
    common = _build_common(c, _u("dbqcfg"))

    # Two 'db' bindings: this is check_structure-INVALID (a Database node must declare
    # exactly one), so create flags it — but the row is saved and the run isn't gated on it.
    node = _post(c, "/nodes/", {"name": _u("two_bind_query"), "type": "Database",
                                "contract": common["db_c"],
                                "bindings_kinds": {"sales": "db", "inventory": "db"},
                                "code_submission": DB_CODE_INVENTORY})
    assert node["valid"] is False  # exactly-one-db rule; documents why, not the thing under test

    graph_id = _graph(c, common, node["name"], {
        "sales":     {"kind": "db", "alias": "sales",     "id": conn_ids[SALES_BINDING_NAME]},
        "inventory": {"kind": "db", "alias": "inventory", "id": conn_ids[INVENTORY_BINDING_NAME]},
    })

    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    # 1200 = inventory row ('north','bolts',1200). Reaching it proves the frozen node kept
    # BOTH binding_kinds entries and get_resources('inventory') hit Inventory Prod, not Sales.
    result = status.get("result") or {}
    assert result.get("sink", {}).get("count") == 1200, json.dumps(status, default=str)


def test_missing_binding_kinds_fails_loudly(c, conn_ids):
    common = _build_common(c, _u("dbqcfg"))

    # No bindings_kinds → self.binding_kinds stays {}. Also check_structure-invalid (zero
    # db bindings), saved anyway.
    node = _post(c, "/nodes/", {"name": _u("no_bind_query"), "type": "Database",
                                "contract": common["db_c"],
                                "code_submission": DB_CODE_INVENTORY})
    assert node["valid"] is False

    # Attach a real binding anyway — irrelevant, because the alias check reads the DECLARED
    # binding_kinds (empty), not the attached _bindings, and fires before get_resources.
    graph_id = _graph(c, common, node["name"], {
        "inventory": {"kind": "db", "alias": "inventory", "id": conn_ids[INVENTORY_BINDING_NAME]},
    })

    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "db", status
    # The exact empty-binding_kinds signature: no declared 'db' binding, expected one of [].
    assert "not a declared 'db' binding" in status["message"], status
    assert "expected one of []" in status["message"], status
