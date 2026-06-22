from temporalio import activity
from app.db.session import SessionLocal
from app.db.repositories import subgraphs as subgraphs_repo
from ..core.subgraph_def import SubgraphDef
from temporalio.exceptions import ApplicationError
from ..nodes.registry import resolve
from..nodes.file import BaseFileNode
from app.db.repositories.cloud_files import is_file_uploaded, delete_file_by_id
from app.workflow_engine.schemas.file_schema import FileRef
import os

@activity.defn
def get_subgraph(subgraph_id: str, user_id: str) -> dict: # this activity is synchronous
    with SessionLocal() as db:                     # created here, not passed in
        row = subgraphs_repo.get_graph(db, user_id=user_id, graph_id=subgraph_id)
        if row is None:
            raise ApplicationError(f"subgraph '{subgraph_id}' not found", non_retryable=True)
        subgraph_def = SubgraphDef(nodes=row.nodes, edges=row.edges, mapping=row.mapping)
        # Lazy import: keep boto3 out of the workflow-module import graph (this
        # activity is imported under imports_passed_through by the executors).
        from app.cloud_storage.object_store import get_object_store
        client = get_object_store()
        for node_id, node_def in subgraph_def.nodes.items():
            if issubclass(resolve(node_def.type), BaseFileNode):
                file_row = is_file_uploaded(db=db, graph_id=subgraph_id, node_id=node_id, user_id=user_id)
                if file_row is None:
                    raise ApplicationError(f"subgraph '{subgraph_id}' is missing a file", non_retryable=True)

                # The file_row says 'uploaded', but the object may have expired (2-day lifecycle
                # rule). Verify it's really there before seeding the FileRef — otherwise the
                # run starts and fails late on NoSuchKey. Clean the stale file_row and ask for a
                # re-upload instead.
                if client.stat(file_row.key) is None:
                    delete_file_by_id(db, user_id=user_id, file_id=file_row.id)
                    raise ApplicationError(f"Subgraph '{subgraph_id}' Node '{node_id}' (file input): uploaded file has expired — please re-upload")

                supported = resolve(node_def.type).supported_formats
                ext = os.path.splitext(file_row.filename)[1].lower()
                if ext not in [fmt.lower() for fmt in supported]:
                    raise ApplicationError(
                        f"Subgraph '{subgraph_id}', Node '{node_id}' (file input): '{file_row.filename}' has unsupported "
                        f"extension '{ext or '(none)'}' (allowed: {supported})"
                    )

                file_ref = FileRef(
                    id=file_row.id,
                    bucket=file_row.bucket,
                    key=file_row.key,
                    filename=file_row.filename,
                    content_type=file_row.content_type,
                    size_bytes=file_row.size_bytes,
                )
                subgraph_def.nodes[node_id].update_config(file_ref.model_dump())

        return subgraph_def.model_dump()  
    # fecthes the subgraph and returns it (subgraph_executor will have the mapping)
    # call this actvity right before starying the child workflow,
    # then the Subgraphdef gets passed as an argument to the child workflow