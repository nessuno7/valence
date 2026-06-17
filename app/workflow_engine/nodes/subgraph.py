from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from temporalio.exceptions import ApplicationError


@register_node("base_subgraph")
class BaseSubgraphNode(BaseNode):
    label = "Subgraph"
    description = "Runs a subgraph"
    
    async def execute(self, inputs, configs=None):
        raise ApplicationError("running a subgraph in actvity", non_retryable = True)
        return {}