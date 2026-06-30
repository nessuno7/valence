from ...schemas.map_schema import subgraph_ref_cntr
from ..base import BaseNode
from ..catalog.registry import register_node

@register_node("subgraph_reference")
class SubgraphReferenceNode(BaseNode):
    contract=subgraph_ref_cntr
    color: str = "#ff00d4"           # palette/border color; None ⇒ frontend default
    label: str = "Subgraph Reference Node"                    # human title; falls back to type string
    description: str = "References a subgraph"              # one-line summary

    async def execute(self, inputs={}, configs=None): # he config input is the subgraph id
        config = self.parse_config(configs)
        value = config.subgraph_id
        return self.emit("default", {"subgraph_id": value})



