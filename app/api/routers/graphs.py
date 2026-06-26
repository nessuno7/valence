# CRUD endpoints for graph definitions
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from functools import partial

from app.db.session import get_db
from app.db.repositories import graphs as graphs_repo
from app.api.deps import MOCK_USER_ID
from app.workflow_engine.core.graph_def import GraphDef
from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.builders.workflow_builder import GraphBuilder, Err
from app.db.repositories.subgraphs import get_subgraph_def

router = APIRouter(prefix="/graphs", tags=["graphs"])


def _errors(result) -> list[str]:
    """validate_with_errors returns an Ok/Err; these graph endpoints only need the
    flat error list (Ok → valid → no errors)."""
    return result.errors if isinstance(result, Err) else []


def _check_structure(graph_def: GraphDef, db: Session, user_id: str = MOCK_USER_ID) -> tuple[bool, list[str]]:
    b = GraphBuilder(partial(get_subgraph_def, db, user_id))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    errors = _errors(b.validate_with_errors())
    return not errors, errors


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
def create_graph(body: GraphPayload, db: Session = Depends(get_db)):
    _validate_node_types(body.nodes)
    graph_def = GraphDef(nodes=body.nodes, edges=body.edges)
    valid, validation_errors = _check_structure(graph_def, db)
    row = graphs_repo.save_graph(db, user_id=MOCK_USER_ID, name=body.name, graph_def=graph_def)
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.get("/")
def list_graphs(db: Session = Depends(get_db)):
    rows = graphs_repo.list_graphs(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "created_at": r.created_at} for r in rows]


@router.get("/{graph_id}")
def get_graph(graph_id: str, db: Session = Depends(get_db)):
    row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    graph_def = GraphDef(nodes=row.nodes, edges=row.edges)
    valid, validation_errors = _check_structure(graph_def, db)
    return {"id": row.id, "name": row.name, "nodes": row.nodes, "edges": row.edges, "created_at": row.created_at, "valid": valid, "validation_errors": validation_errors}


@router.put("/{graph_id}")
def update_graph(graph_id: str, body: GraphPayload, db: Session = Depends(get_db)):
    _validate_node_types(body.nodes)
    graph_def = GraphDef(nodes=body.nodes, edges=body.edges)

    # Prune edges left dangling by a changed subgraph boundary (the canvas can't render
    # them — invisible deadweight the user can't remove) and re-validate on the cleaned
    # set. Done only here on save, so the pruned edges are persisted and every later
    # read (GET, start_run) sees them. prune_dead_edges is a no-op when validation
    # short-circuited on a cycle / missing subgraph, so a hard error never prunes.
    b = GraphBuilder(partial(get_subgraph_def, db, MOCK_USER_ID))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    validation_errors = _errors(b.validate_with_errors())
    if b.prune_dead_edges():
        graph_def.edges = b._edges
        b = GraphBuilder(partial(get_subgraph_def, db, MOCK_USER_ID))
        b._nodes = graph_def.nodes
        b._edges = graph_def.edges
        validation_errors = _errors(b.validate_with_errors())
    valid = not validation_errors

    row = graphs_repo.update_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id, name=body.name, graph_def=graph_def)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    return {"id": row.id, "name": row.name, "edges": row.edges, "valid": valid, "validation_errors": validation_errors}


@router.delete("/{graph_id}", status_code=204)
def delete_graph(graph_id: str, db: Session = Depends(get_db)):
    if not graphs_repo.delete_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id):
        raise HTTPException(status_code=404, detail="Graph not found")
