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
        raise ApplicationError("subgraph node cannot run as an activity; it must be expanded by the executor", non_retryable=True)