from ..core.contract import NodeContract
from pydantic import BaseModel
from typing import Generic, TypeVar
from .catalog.registry import register_schema

T = TypeVar("T")

@register_schema("Collection")
class Collection(BaseModel, Generic[T]):
    items: list[T]


@register_schema("SubgraphReference")
class SubgraphReference(BaseModel):
    subgraph_id: str

map_contract = NodeContract(
    input_ports={"collection":Collection[T], "subgraph": SubgraphReference},
    output_slots={"collection": Collection[T]}
)

subgraph_ref_cntr = NodeContract(
    input_ports={},
    output_slots={"default": SubgraphReference},
    config_schema=SubgraphReference # user will input either the id or the name of the subgraph
)


