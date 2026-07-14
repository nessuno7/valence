from pydantic import BaseModel
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from app.workflow_engine.core.binding import ResourceRef
from ...dev.nodes.base import BaseNode

class BaseExecutorInput(BaseModel):
    graph_def: GraphDef | SubgraphDef
    user_id: str
    subgraph_dict: dict[str, SubgraphDef]
    nodes_dict: dict[str, type[BaseNode]]

class SubgraphExecutorInput(BaseExecutorInput):
    subgraph_inputs: dict
    user_id: str
    graph_root_node_id:str
    all_bindings: dict[str, ResourceRef]
