"""End-to-end DEV user-node DB pipeline, driven ONLY through the HTTP API.

A "dev" user node (dev=True) runs its code_submission in-process on the worker — no
docker sandbox — with `self` in scope. So unlike a `Database` base-type node (where the
base class runs the SQL and the user code only returns an alias/param spec), a dev node's
OWN code reaches the database through the inherited Node functions: it calls
`self.get_resources("sales")` to resolve the bound `db` connection to a live SQLAlchemy
Engine, opens it, runs the query, and `return`s the slot payload the base emits.

Pipeline (dev db trigger -> sink):
  db    (Trigger, no inputs)  -> {value: <COUNT(*)>}   (IntBox; queries via self.get_resources)
  sink  (value: int)          -> {count: value}        (terminal)

The db node declares one `db` binding (alias "sales"), bound to the REAL seeded
"Sales Prod" connection; its code counts the 'widget' sales rows through self.

Requires the full stack up (`make up`) AND the demo DBs seeded (`make seed-all`), which
registers the Postgres "Sales Prod" connection. Skips if the app is unreachable or that
binding is absent.
"""
import json

import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

SALES_BINDING_NAME = "Sales Prod"   # registered by scripts/start_test_db.sh (make seed-all)

# Runs in-process on the worker (dev=True), with `self` bound. It opens and queries the DB
# entirely through the inherited Node function `self.get_resources` — the whole point of
# this test — then returns the output slot payload for the Trigger base to emit.
DEV_DB_CODE = (
    "def run(configs):\n"
    "    from sqlalchemy import text\n"
    "    engine = self.get_resources('sales')\n"
    "    with engine.connect() as conn:\n"
    "        n = conn.execute(text(\"SELECT COUNT(*) FROM sales WHERE product = 'widget'\")).scalar()\n"
    "    return {'default': {'value': int(n)}}\n"
)


def test_dev_db_node_pipeline_queries_through_self(c, intbox_trigger_contract, count_sink):
    # id of the seeded 'Sales Prod' connection, or skip if `make seed-all` hasn't run.
    r = c.get("/resources/db-connections")
    assert r.status_code == 200, r.text
    sales_conn_id = next((row["id"] for row in r.json() if row["name"] == SALES_BINDING_NAME), None)
    if sales_conn_id is None:
        pytest.skip(f"db binding {SALES_BINDING_NAME!r} not registered — run `make seed-all`")

    # A dev Trigger node: no inputs, one 'db' binding (alias "sales"), dev=True so its code
    # runs in-process and can call self.get_resources. Emits an IntBox {value}.
    db_n = live.ensure(c, "/nodes/", {"name": "shared_dev_sales_query", "type": "Trigger",
                                      "contract": intbox_trigger_contract,
                                      "binding_kinds": {"sales": "db"}, "dev": True,
                                      "code_submission": DEV_DB_CODE})

    graph = {
        "name": _u("dev_db_pipeline"),
        "nodes": {
            "db": {"id": "db", "type": db_n,
                   "bindings": {"sales": {"kind": "db", "alias": "sales", "id": sales_conn_id}}},
            "sink": {"id": "sink", "type": count_sink},
        },
        "edges": [
            {"from_node_id": "db", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]

    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)

    # The seeded sales table has exactly one 'widget' row → COUNT(*) = 1, so the sink
    # surfaces count == 1 only if self.get_resources('sales') opened the bound DB.
    result = status.get("result") or {}
    assert result.get("sink", {}).get("count") == 1, json.dumps(status, default=str)
