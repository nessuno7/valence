from ..base import BaseNode
from ..catalog.registry import register_node
from ...schemas.map_schema import map_contract
from temporalio.exceptions import ApplicationError


@register_node("map_node")
class MapNode(BaseNode):
    contract=map_contract
    color: str = "#ff00d4"           # palette/border color; None ⇒ frontend default
    label: str = "Map Node"                    # human title; falls back to type string
    description: str = "executes the subgraph's action on every item of the collection"              # one-line summary

    async def execute(self, inputs={}, configs=None): # he config input is the subgraph id
        raise ApplicationError("running a subgraph in actvity", non_retryable=True)

