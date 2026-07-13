from ..base import BaseNode
from ....nodes.registry import register_node
from temporalio.exceptions import ApplicationError


@register_node("base_subgraph")
class BaseSubgraphNode(BaseNode):
    category = "subgraph"
    color = "#be185d"
    label = "Subgraph"
    description = "Runs a subgraph"
    validate_config_at_build = False   # no contract; boundary is validated separately
    
    async def execute(self, inputs, configs=None):
        raise ApplicationError("running a subgraph in actvity", non_retryable = True)