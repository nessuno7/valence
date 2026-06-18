from temporalio import activity
from app.db.session import SessionLocal
from app.db.repositories import subgraphs as subgraphs_repo
from ..core.subgraph_def import SubgraphDef
from temporalio.exceptions import ApplicationError

@activity.defn
def get_subgraph(subgraph_id: str, user_id: str) -> dict: # this activity is synchronous
    with SessionLocal() as db:                     # created here, not passed in
        row = subgraphs_repo.get_graph(db, user_id=user_id, graph_id=subgraph_id)
        if row is None:
            raise ApplicationError(f"subgraph '{subgraph_id}' not found", non_retryable=True)
        return SubgraphDef(nodes=row.nodes, edges=row.edges, mapping=row.mapping).model_dump()  
    # fecthes the subgraph and returns it (subgraph_executor will have the mapping)
    # call this actvity right before starying the child workflow,
    # then the Subgraphdef gets passed as an argument to the child workflow