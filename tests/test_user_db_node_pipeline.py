"""End-to-end user-defined DB-query pipeline, driven ONLY through the HTTP API.

Builds a user `Database` node (base type "Database") via the API — its own schema,
contract and code_submission — wires a minimal graph around it, binds it to a REAL
seeded DB connection, runs it on the live stack, and asserts the terminal count.

Pipeline (trigger -> db query -> sink):
  trigger  ()                     -> {sentence: "widget"}      (SingleString)
  db       (sales: SingleString)  -> {value: <COUNT(*)>}       (IntBox, runs the SQL)
  sink     (value: int)           -> {count: value}            (terminal)

The db node declares one `db` binding (alias "sales"), a config carrying the single
`query` field (the SQL), and a code_submission that returns the alias / bindparam
mapping / output spec the Database base type expects. The query counts `sales` rows
for a product, using the trigger's sentence as the `:product` bindparam.

Requires the full stack up (`make up`) AND the demo DBs seeded/registered
(`make seed-all`), which creates the Postgres "Sales Prod" binding this test targets.
Skips if the app is unreachable or that binding is absent.
"""
import json

import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

SALES_BINDING_NAME = "Sales Prod"   # registered by scripts/start_test_db.sh (make seed-all)


def _sales_connection_id(c) -> str:
    """The id of the seeded 'Sales Prod' db connection, or skip if it isn't there
    (i.e. `make seed-all` hasn't run)."""
    r = c.get("/resources/db-connections")
    assert r.status_code == 200, r.text
    for conn in r.json():
        if conn["name"] == SALES_BINDING_NAME:
            return conn["id"]
    pytest.skip(f"db binding {SALES_BINDING_NAME!r} not registered — run `make seed-all`")


# ── node bodies (run inside the sandbox) ──────────────────────────────────────
# trigger: no input, no config → emit the product name for the db node to query on.
TRIGGER_CODE = "def run(configs):\n    return {'default': {'sentence': 'widget'}}\n"
# db node: returns ONLY the alias / bindparam mapping / output spec — the Database base
# type runs the SQL itself. :product is fed from the input port's sentence field.
DB_CODE = (
    "def run(sales, configs):\n"
    "    return {\n"
    "        'alias': 'sales',\n"
    "        'params': {'product': 'sales.sentence'},\n"
    "        'output': {'type': 'base', 'field': 'value'},\n"
    "    }\n"
)


def test_user_db_node_pipeline_runs_to_completion(c, query_config_schema,
                                                  singlestring_trigger_contract, count_sink):
    sales_conn_id = _sales_connection_id(c)

    # ── db contract: SingleString in -> IntBox out, config = shared {query} schema.
    # Stable names — created once, reused each run. The trigger contract, {query} config
    # schema and count sink all come from the shared catalog.
    db_c = live.ensure(c, "/contracts/", {"name": "shared_SalesDbC",
                                          "input_ports": {"sales": "SingleString"},
                                          "output_slots": {"default": "IntBox"},
                                          "config_schema": query_config_schema})

    # ── nodes (trigger's 'widget' sentence + the db node are this test's own) ──
    trg_n = live.ensure(c, "/nodes/", {"name": "shared_widget_trigger", "type": "Trigger",
                                       "contract": singlestring_trigger_contract,
                                       "code_submission": TRIGGER_CODE})
    # Database node: one 'db' binding (alias "sales") + its query/mapping code.
    db_n = live.ensure(c, "/nodes/", {"name": "shared_sales_query", "type": "Database", "contract": db_c,
                                      "binding_kinds": {"sales": "db"}, "code_submission": DB_CODE})
    sink_n = count_sink

    # ── graph: trigger -> db -> sink; the db node is bound to the seeded DB ─────
    graph = {
        "name": _u("db_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": trg_n},
            "db": {"id": "db", "type": db_n,
                   "config": {"query": "SELECT COUNT(*) FROM sales WHERE product = :product"},
                   "bindings": {"sales": {"kind": "db", "alias": "sales", "id": sales_conn_id}}},
            "sink": {"id": "sink", "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "db", "to_port": "sales"},
            {"from_node_id": "db", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]

    # ── run it and wait for completion ─────────────────────────────────────────
    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # The seeded sales table has exactly one 'widget' row → COUNT(*) = 1.
    result = status.get("result") or {}
    assert result.get("sink", {}).get("count") == 1, json.dumps(status, default=str)
