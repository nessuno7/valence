from pydantic import BaseModel
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef

class BaseExecutorInput(BaseModel):
    graph_def: GraphDef | SubgraphDef
    user_id: str

class SubgraphExecutorInput(BaseExecutorInput):
    subgraph_inputs: dict
    previous_subgraphs: dict[str, SubgraphDef]
    user_id: str
    graph_root_node_id:str
