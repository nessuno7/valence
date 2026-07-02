"""Demo DB node — exercises the resource-binding chain end to end.

Declares a single binding slot (`sales` : kind `db`), so the frontend renders a
`db` slot on its top edge; the user attaches a saved DB connection to it. At run
time the node resolves that binding to a live, pooled SQLAlchemy Engine via
`self.get_resources("sales")`, runs the configured SQL, and emits a row count +
a short preview of the first row.

Shape: no inputs (so it's a trigger — wire it straight into a sink) and its output
is a TriggerOutput ({number, name}) so it plugs into the existing v1_sink.

SQLAlchemy is imported LAZILY inside execute(): this module is imported in the
Temporal workflow sandbox (via nodes/__init__), and — like bindings/db.py — the DB
engine machinery must stay out of that path. execute() runs in the activity (a
plain `def`, so node_runner offloads it to a thread), where the import is fine.
"""
from pydantic import BaseModel

from ..base import BaseNode
from ..catalog.registry import register_node
from ...core.contract import NodeContract
from ...schemas.common_contracts import TriggerOutput


class SqlQueryConfig(BaseModel):
    query: str = "SELECT 1"


demo_db_query_cntr = NodeContract(
    input_ports={},                          # no inputs → acts as a trigger
    output_slots={"default": TriggerOutput},  # {number, name} → feeds v1_sink
    config_schema=SqlQueryConfig,
)


@register_node("demo_db_query")
class DemoDbQueryNode(BaseNode):
    category = "db"
    color = "#0d9488"
    label = "DB Query (demo)"
    description = "Runs a SQL query against an attached db binding; emits the row count."
    contract = demo_db_query_cntr

    # One named binding slot: alias "sales", kind "db". Surfaces as a top-edge slot
    # in the UI; the builder validates whatever the user attaches against this.
    binding_kinds = {"sales": "db"}

    # Sync (blocking DB driver) → node_runner runs this in a thread.
    def execute(self, inputs, configs=None):
        from sqlalchemy import text                    # lazy: keep SQLAlchemy out of the sandbox

        cfg = self.parse_config(configs)               # SqlQueryConfig(query=...)
        engine = self.get_resources("sales")           # kind="db" → pooled sync Engine
        with engine.connect() as conn:
            rows = conn.execute(text(cfg.query)).fetchall()

        preview = str(tuple(rows[0])) if rows else "(no rows)"
        return self.emit("default", {"number": len(rows), "name": f"{len(rows)} row(s); first={preview}"})
