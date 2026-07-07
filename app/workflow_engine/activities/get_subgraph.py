from temporalio import activity
from app.db.session import SessionLocal
from app.db.repositories import subgraphs as subgraphs_repo
from ..core.graphs.subgraph_def import SubgraphDef
from temporalio.exceptions import ApplicationError
from app.workflow_engine.builders.file_seeding import seed_graph, SeedError

@activity.defn
def get_subgraph(subgraph_id: str, user_id: str) -> dict: # this activity is synchronous
    with SessionLocal() as db:                     # created here, not passed in
        row = subgraphs_repo.get_graph(db, user_id=user_id, graph_id=subgraph_id)
        if row is None:
            raise ApplicationError(f"subgraph '{subgraph_id}' not found", non_retryable=True)
        subgraph_def = SubgraphDef(nodes=row.nodes, edges=row.edges, resources=row.resources, mapping=row.mapping)
        # Lazy import: keep boto3 out of the workflow-module import graph (this
        # activity is imported under imports_passed_through by the executors).
        # Seed against the subgraph's own store (default or the user's override).
        from ..bindings.cloud_store import get_graph_store
        client = get_graph_store(row.resources, user_id)
        
        try:
            seed_graph(
                db=db,
                client=client,
                graph_def=subgraph_def,
                graph_id=subgraph_id,
                user_id=user_id
            )
        except SeedError as e:
            raise ApplicationError(str(e))

        return subgraph_def.model_dump()  
    # fecthes the subgraph and returns it (subgraph_executor will have the mapping)
    # call this actvity right before starying the child workflow,
    # then the Subgraphdef gets passed as an argument to the child workflow