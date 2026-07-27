from ..base import BaseNode
from ....nodes.registry import register_node
from ...map_schemas import map_contract
from temporalio.exceptions import ApplicationError


@register_node("map_node")
class MapNode(BaseNode):
    contract=map_contract
    color: str = "#ff00d4"           # palette/border color; None ⇒ frontend default
    label: str = "Map Node"                    # human title; falls back to type string
    description: str = "executes the subgraph's action on every item of the collection"              # one-line summary

    async def execute(self, inputs=None, configs=None): # he config input is the subgraph id
        raise ApplicationError("map node cannot run as an activity; it must be expanded by the executor", non_retryable=True)

