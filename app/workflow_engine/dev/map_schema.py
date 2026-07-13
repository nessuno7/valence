from ..core.contract import NodeContract
from pydantic import BaseModel
from typing import Generic, TypeVar
from ..schemas.registry import register_schema, CONTAINERS
from ..contracts.registry import register_contract

T = TypeVar("T")

class Collection(BaseModel, Generic[T]):
    items: list[T]

# Collection is a container, not a leaf schema: user field specs reference it as
# {"container": "Collection", "arg": <spec>} → Collection[<type>], exactly like
# list. Registered here (after the class) rather than in registry.py to avoid a
# circular import — registry is imported by this module, so it can't import
# Collection itself. Mirrors how @register_schema mutates _schema_registry.
CONTAINERS["Collection"] = Collection


@register_schema("SubgraphReference")
class SubgraphReference(BaseModel):
    subgraph_id: str

map_contract = register_contract("map_contract", NodeContract(
    input_ports={"collection":Collection[T], "subgraph": SubgraphReference},
    output_slots={"collection": Collection[T]}
))

subgraph_ref_cntr = register_contract("subgraph_ref_cntr", NodeContract(
    input_ports={},
    output_slots={"default": SubgraphReference},
    config_schema=SubgraphReference # user will input either the id or the name of the subgraph
))


