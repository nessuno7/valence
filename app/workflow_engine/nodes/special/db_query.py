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
from ...schemas.common_contracts import TriggerOutput, SingleString, IntBox
from ..core.trigger import BaseTriggerNode

class SqlQueryConfig(BaseModel):
    query: str 


demo_db_query_cntr = NodeContract(
    input_ports={},                          # no inputs → acts as a trigger
    output_slots={"default": TriggerOutput},  # {number, name} → feeds v1_sink
    config_schema=SqlQueryConfig,
)

class BaseDbQueryNode(BaseNode):
    """Shared base for DB-query nodes.

    CONVENTION — one name, four roles. For every data path this node handles, the
    SAME string is deliberately reused as all of:
      1. an input port      (contract.input_ports[name])
      2. an output slot     (contract.output_slots[name])
      3. a binding alias    (binding_kinds[name] = "db")
      4. a config field      (getattr(cfg, name) — one query field per path)

    `execute_query_dict` leans on this: it iterates the parsed input ports and, for
    each `port`, resolves the binding via `get_resources(port)`, looks up the SQL via
    `getattr(cfg, port)`, and emits on the slot `port`. So adding a "sales" path
    means adding "sales" in ALL FOUR places above; renaming one without the others
    silently resolves the wrong binding or raises KeyError at run time. Nothing
    enforces the lockstep — it's a convention the node author must keep.
    """
    category = "db"
    color = "#0d9488"

    def execute_query_dict(self, input, cfg):
        from sqlalchemy import text                    # lazy: keep SQLAlchemy out of the sandbox

        output_dict = {}
        for port, single_input in input.items():
            # port == binding alias == output slot == config field (see class docstring)
            engine = self.get_resources(port)
            with engine.connect() as conn:

                result = conn.execute(
                    text(getattr(cfg, port)),
                    single_input.model_dump() | {"table":port}
                ).scalar()
            output_dict |= self.emit(port, {"value": int(result) if result is not None else 0})

        return output_dict


@register_node("trigger_db_query")
class TriggerDbQueryNode(BaseDbQueryNode, BaseTriggerNode):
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
    

class SqlQueryConfig2(BaseModel):
    # Bind param is :sentence because the input port schema is SingleString{sentence}.
    sales: str = "SELECT SUM(amount) FROM sales WHERE product = :sentence"
    inventory: str = "SELECT SUM(quantity) FROM inventory WHERE item = :sentence"

processor_db_query_cntr = NodeContract(
    # Reuse the shared SingleString / IntBox contracts rather than bespoke schemas:
    # edge validation is identity-based (the from-slot schema must be the SAME OBJECT
    # as the to-port schema), so a structurally-identical but distinct class would
    # never connect to a string trigger / int sink.
    input_ports={"sales": SingleString, "inventory": SingleString},
    output_slots={"sales": IntBox, "inventory": IntBox},
    config_schema=SqlQueryConfig2,
)

@register_node("processor_db_query")
class ProcessorDbQueryNode(BaseDbQueryNode):
    label = "DB Query processor"
    description = "Runs a SQL query against an attached db binding. The names of the input ports can be used directly inside the SQL query"
    contract = processor_db_query_cntr

    # One named binding slot: alias "sales", kind "db". Surfaces as a top-edge slot
    # in the UI; the builder validates whatever the user attaches against this.
    binding_kinds = {
                    "sales": "db",
                    "inventory": "db"
                    }

    # Sync (blocking DB driver) → node_runner runs this in a thread.
    def execute(self, inputs, configs=None):
        input = self.parse_inputs(inputs)
        cfg = self.parse_config(configs)               # SqlQueryConfig(query=...)
        
        return self.execute_query_dict(input, cfg)
        
        