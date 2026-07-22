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
from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...db_schemas import demo_db_query_cntr, processor_db_query_cntr
from ..core.trigger import BaseTriggerNode
from ....core.contract import NodeContract


@register_type("Database")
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

    PARAM-CODE CONTRACT (`execute`). The user snippet returns a dict:
      - "alias": the db binding alias to run against; must match the single declared
        'db' binding (check_structure enforces exactly one).
      - "params": {bindparam_name: "port.nested.field"} — a dotted path into the
        inputs for each `:bindparam` in the query; every path must resolve.
      - "output": {"type": one of base | list[base] | BaseModel | Collection,
        "field": <name>}. `field` is REQUIRED for base/list[base] (names the emitted
        field) and ignored for BaseModel/Collection (the row(s) ARE the schema;
        Collection is emitted under "items").

    OPEN QUESTION: behaviour when the query returns no value is only partly defined
    (BaseModel raises on no rows; base/list[base] pass through scalar()/scalars()).

    TODO(frontend): surface/enforce these constraints in the editor so a user can't
    build a node that only fails at run time — everything above is validated
    server-side, but the UI should guide before submission.
    """
    category = "db"
    color = "#0d9488"
    code_instructions = (
        "A Database node runs a SQL query (written in the node's config, one per "
        "`db` binding) against the one attached `db` binding. Your `run` receives "
        "the input port(s) and `configs` and returns a dict with three keys — it "
        "does NOT run the query or return slot payloads:\n"
        "  - `alias`: the db binding alias to run against (must match the declared "
        "'db' binding).\n"
        "  - `params`: {bindparam_name: \"port.nested.field\"} — a dotted path into "
        "the inputs for each `:bindparam` in the query.\n"
        "  - `output`: {\"type\": one of \"base\" | \"list[base]\" | \"BaseModel\" | "
        "\"Collection\", \"field\": <name>}. `field` names the emitted field for "
        "`base`/`list[base]`; it is ignored for `BaseModel`/`Collection` (the row(s) "
        "themselves are the output schema).\n"
        'Example: `return {"alias": "sales", "params": {"id": "query_data.id"}, '
        '"output": {"type": "base", "field": "total"}}`.'
    )

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # db query: has at least 1 db type binding
        errors = []
        if sum(1 for kind in binding_kinds.values() if kind == "db") != 1:
            errors.append("Database node must declare exactly one 'db' binding to query")
        
        if len(contract.output_slots.keys()) != 1:
            errors.append("Database node must contain only 1 output slot")    
        return errors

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

    async def execute(self, inputs, configs, code_submission):
        from temporalio.exceptions import ApplicationError
        import asyncio
        from sqlalchemy import text

        cfg = self.parse_config(configs)
        helper = await self.user_node_helper(inputs, configs, code_submission)
        if helper["status"] != "ok":
            raise ApplicationError(helper["error"], non_retryable=True)

        code_output_dict = helper["result"]                       # {alias: {params}}
        # Fail loud if the snippet's aliases don't match the declared bindings/queries.
        
        params_mapping = code_output_dict["params"]
        db_alias = code_output_dict["alias"]
        output_map = code_output_dict["output"] # {"field": None, "type": ...}

        if self.binding_kinds.get(db_alias) != "db":
            raise ApplicationError(
                f"param code returned db alias {db_alias!r}, which is not a declared 'db' binding; "
                f"expected one of {sorted(a for a, k in self.binding_kinds.items() if k == 'db')}",
                non_retryable=True,
            )
        
        engine = self.get_resources(db_alias)

        seeded_mapping = {}
        for param, mapping in params_mapping.items():
            key_order = mapping.split(".")
            _in = inputs
            for key in key_order:
                try:
                    _in = _in[key]
                except (KeyError, TypeError, IndexError) as e:
                    raise ApplicationError(
                        f"param {param!r}: path {mapping!r} does not resolve against the node "
                        f"inputs (failed at segment {key!r})",
                        non_retryable=True,
                    ) from e
            seeded_mapping[param] = _in

        slot_name = next(iter(self.contract.output_slots.keys()))

        def _run():                                   # blocking DB work → offloaded to a thread
            with engine.connect() as conn:
                result = conn.execute(text(cfg.query), seeded_mapping)
                if output_map["type"] == "base":
                    return self.emit(slot_name, {output_map["field"]: result.scalar()})
                elif output_map["type"] == "list[base]":
                    return self.emit(slot_name, {output_map["field"]: result.scalars().all()})
                elif output_map["type"] == "BaseModel":
                    row = result.mappings().first()
                    if row is None:
                        raise ApplicationError(
                            "query returned no rows, but output type 'BaseModel' expects "
                            "exactly one row",
                            non_retryable=True,
                        )
                    return self.emit(slot_name, row)
                elif output_map["type"] == "Collection":
                    return self.emit(slot_name, {"items": result.mappings().all()})  # collection needs items
                else:
                    raise ApplicationError(
                        f"param code returned unknown output type {output_map['type']!r}; "
                        f"expected one of: base, list[base], BaseModel, Collection",
                        non_retryable=True,
                    )

        return await asyncio.to_thread(_run)
    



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
        
        