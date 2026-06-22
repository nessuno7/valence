# CRUD endpoints for graph definitions
import os
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.repositories import subgraphs as subgraphs_repo
from app.db.repositories.subgraphs import get_subgraph_def
from app.db.repositories.cloud_files import is_file_uploaded, delete_file_by_id
from app.api.deps import MOCK_USER_ID
from app.cloud_storage.object_store import ObjectStore, get_object_store
from app.workflow_engine.core.subgraph_def import SubgraphDef, SubgraphCycleError, SubgraphNotFoundError
from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.nodes.file import BaseFileNode
from app.workflow_engine.builders.subgraph_builder import SubgraphBuilder, Ok, Err
from functools import partial

router = APIRouter(prefix="/subgraphs", tags=["graphs"])

# TODO: MUST MODIFY ALL vlidate_with_error() calls for subgraphBuilder
# example is:
"""
valid = True
    validation_errors = []
    match validation:
        case Ok(internal_mapping):
            graph_def.mapping = internal_mapping
        case Err(errors):
            graph_def.mapping = None
            validation_errors = errors
            valid= False
    row = subgraphs_repo.save_graph(db, user_id=MOCK_USER_ID, name=body.name, graph_def=graph_def)
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}
"""

def _check_structure(graph_def: SubgraphDef, db:Session, user_id:str=MOCK_USER_ID, root_id:str|None=None) -> Ok | Err:
    b = SubgraphBuilder("_", partial(get_subgraph_def, db, user_id))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    # Seed the graph's own id into the ancestor path so a direct self-reference is
    # caught on the first save (otherwise the self-edge only surfaces on the second
    # update, once the stored copy already contains it).
    seen = (root_id,) if root_id else ()
    # SubgraphBuilder.validate_with_errors is the recursive function, so the hard
    # errors are caught here at its top-level call (not inside the method).
    try:
        return b.validate_with_errors(seen)
    except SubgraphCycleError as e:
        return Err([f"Subgraph cycle: {' -> '.join(e.cycle)}"])
    except SubgraphNotFoundError as e:
        return Err([f"Subgraph '{e.subgraph_id}' is missing — it may have been deleted"])


def _file_warnings(graph_def: SubgraphDef, db: Session, store: ObjectStore, *, graph_id: str, user_id: str = MOCK_USER_ID) -> list[str]:
    """Non-blocking readiness check: same file logic as the get_subgraph activity,
    but it collects warnings instead of raising. Kept OUT of validation_errors so a
    missing/expired upload never flips the subgraph invalid (mapping=None) — it's
    run-time readiness, not a structural defect. Stale rows are pruned (mirrors the
    GET /files endpoint) so a re-upload is requested cleanly."""
    warnings: list[str] = []
    for node_id, node_def in graph_def.nodes.items():
        if not issubclass(resolve(node_def.type), BaseFileNode):
            continue
        row = is_file_uploaded(db=db, graph_id=graph_id, node_id=node_id, user_id=user_id)
        if row is None:
            warnings.append(f"Node '{node_id}' (file input): no file uploaded")
            continue
        if store.stat(row.key) is None:
            delete_file_by_id(db, user_id=user_id, file_id=row.id)
            warnings.append(f"Node '{node_id}' (file input): uploaded file has expired — please re-upload")
            continue
        supported = resolve(node_def.type).supported_formats
        ext = os.path.splitext(row.filename)[1].lower()
        if ext not in [fmt.lower() for fmt in supported]:
            warnings.append(
                f"Node '{node_id}' (file input): '{row.filename}' has unsupported "
                f"extension '{ext or '(none)'}' (allowed: {supported})"
            )
    return warnings


class GraphPayload(BaseModel):
    name: str
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]


def _validate_node_types(nodes: dict[str, NodeDef]):
    for node_def in nodes.values():
        try:
            resolve(node_def.type)
        except KeyError:
            raise HTTPException(status_code=422, detail=f"Unknown node type: '{node_def.type}'")


@router.post("/", status_code=201)
def create_graph(body: GraphPayload, db: Session = Depends(get_db), store: ObjectStore = Depends(get_object_store)):
    _validate_node_types(body.nodes)
    graph_def = SubgraphDef(nodes=body.nodes, edges=body.edges)
    validation = _check_structure(graph_def, db=db)
    valid = True
    validation_errors = []
    match validation:
        case Ok(_, internal_mapping):
            graph_def.mapping = internal_mapping
        case Err(errors):
            graph_def.mapping = None
            validation_errors = errors
            valid= False
    row = subgraphs_repo.save_graph(db, user_id=MOCK_USER_ID, name=body.name, graph_def=graph_def)
    # Uploads are keyed by the subgraph id, which only exists after save → check now.
    file_warnings = _file_warnings(graph_def, db, store, graph_id=row.id)
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors, "file_warnings": file_warnings}


@router.get("/")
def list_graphs(db: Session = Depends(get_db)):
    rows = subgraphs_repo.list_graphs(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "created_at": r.created_at} for r in rows]


@router.get("/{graph_id}")
def get_graph(graph_id: str, db: Session = Depends(get_db), store: ObjectStore = Depends(get_object_store)):
    row = subgraphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    graph_def = SubgraphDef(nodes=row.nodes, edges=row.edges)
    validation = _check_structure(graph_def, db=db, root_id=graph_id)
    valid = True
    validation_errors = []
    match validation:
        case Ok(_, internal_mapping):
            graph_def.mapping = internal_mapping
        case Err(errors):
            graph_def.mapping = None
            validation_errors = errors
            valid= False

    file_warnings = _file_warnings(graph_def, db, store, graph_id=graph_id)
    return {"id": row.id, "name": row.name, "nodes": row.nodes, "edges": row.edges, "created_at": row.created_at, "valid": valid, "validation_errors": validation_errors, "file_warnings": file_warnings}


@router.put("/{graph_id}")
def update_graph(graph_id: str, body: GraphPayload, db: Session = Depends(get_db), store: ObjectStore = Depends(get_object_store)):
    _validate_node_types(body.nodes)
    graph_def = SubgraphDef(nodes=body.nodes, edges=body.edges)

    validation = _check_structure(graph_def, db=db, root_id=graph_id)
    valid = True
    validation_errors = []
    match validation:
        case Ok(_, internal_mapping):
            graph_def.mapping = internal_mapping
        case Err(errors):
            graph_def.mapping = None
            validation_errors = errors
            valid= False

    row = subgraphs_repo.update_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id, name=body.name, graph_def=graph_def)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    file_warnings = _file_warnings(graph_def, db, store, graph_id=graph_id)
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors, "file_warnings": file_warnings}


@router.delete("/{graph_id}", status_code=204)
def delete_graph(graph_id: str, db: Session = Depends(get_db)):
    if not subgraphs_repo.delete_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id):
        raise HTTPException(status_code=404, detail="Graph not found")
