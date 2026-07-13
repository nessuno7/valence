"""Schemas & contracts for the demo DB-query nodes.

Moved out of nodes/special/db_query.py so type declarations live in dev/ alongside
the other node contracts, keeping the node module to node logic. These reuse the
shared TriggerOutput / SingleString / IntBox from common_contracts so edge
validation (identity-based) still connects them to the existing trigger/sink nodes.

NOTE: unlike common_contracts.py, these are NOT registered via register_contract —
they're plain declarations attached directly to the node's `.contract` (same as
they were in db_query.py). Wrap them in register_contract if you want them in the
developer contract catalog.
"""
from pydantic import BaseModel

from ..core.contract import NodeContract
from .common_contracts import TriggerOutput, SingleString, IntBox


class SqlQueryConfig(BaseModel):
    query: str


demo_db_query_cntr = NodeContract(
    input_ports={},                           # no inputs → acts as a trigger
    output_slots={"default": TriggerOutput},  # {number, name} → feeds v1_sink
    config_schema=SqlQueryConfig,
)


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
