# CRUD endpoints for graph definitions
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from functools import partial

from app.db.session import get_db
from app.db.repositories import graphs as graphs_repo
from app.api.deps import MOCK_USER_ID
from app.api.routers._common import GraphPayload, validate_node_types
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.workflow_engine.builders.graphs.graph_builder import GraphBuilder, Err
from app.db.repositories.subgraphs import get_subgraph_def
from app.workflow_engine.bindings.registry import ref_exists
from app.workflow_engine.core.binding import default_binding_pool
from app.workflow_engine.nodes.materialize import build_nodes_dict

router = APIRouter(prefix="/graphs", tags=["graphs"])


def _validate(b: GraphBuilder) -> tuple[list[str], list[str]]:
    """Run the builder → (errors, warnings). validate_with_errors returns Ok|Err;
    warnings are collected on the builder instance and read alongside, regardless
    of validity."""
    result = b.validate_with_errors()
    errors = result.errors if isinstance(result, Err) else []
    return errors, b._warnings


def _check_structure(graph_def: GraphDef, db: Session, user_id: str = MOCK_USER_ID) -> tuple[bool, list[str], list[str]]:
    b = GraphBuilder(func=partial(get_subgraph_def, db, user_id), ref_check_func=partial(ref_exists, db=db, user_id=user_id), user_nodes_dict=build_nodes_dict(db, user_id=user_id))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    b._bindings = default_binding_pool(graph_def.resources)   # default store + user overrides, mirroring runtime graph_executor
    errors, warnings = _validate(b)
    return not errors, errors, warnings


@router.post("/", status_code=201)
def create_graph(body: GraphPayload, db: Session = Depends(get_db)):
    validate_node_types(body.nodes, build_nodes_dict(db, user_id=MOCK_USER_ID))
    graph_def = GraphDef(nodes=body.nodes, edges=body.edges, resources=body.resources)
    valid, validation_errors, warnings = _check_structure(graph_def, db)
    row, webhook_secret = graphs_repo.save_graph(db, user_id=MOCK_USER_ID, name=body.name, graph_def=graph_def)
    # webhook_secret is returned ONLY here, once — it signs webhook-triggered runs and is
    # never retrievable again (GET/list must not expose it).
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors, "warnings": warnings, "webhook_secret": webhook_secret}


@router.get("/")
def list_graphs(db: Session = Depends(get_db)):
    rows = graphs_repo.list_graphs(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "created_at": r.created_at} for r in rows]


@router.get("/{graph_id}")
def get_graph(graph_id: str, db: Session = Depends(get_db)):
    row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    graph_def = GraphDef(nodes=row.nodes, edges=row.edges, resources=row.resources)

    valid, validation_errors, warnings = _check_structure(graph_def, db)
    return {"id": row.id, "name": row.name, "nodes": row.nodes, "edges": row.edges, "created_at": row.created_at, "valid": valid, "validation_errors": validation_errors, "warnings": warnings}


@router.put("/{graph_id}")
def update_graph(graph_id: str, body: GraphPayload, db: Session = Depends(get_db)):
    validate_node_types(body.nodes, build_nodes_dict(db, user_id=MOCK_USER_ID))
    graph_def = GraphDef(nodes=body.nodes, edges=body.edges, resources=body.resources)

    # Prune edges left dangling by a changed subgraph boundary (the canvas can't render
    # them — invisible deadweight the user can't remove) and re-validate on the cleaned
    # set. Done only here on save, so the pruned edges are persisted and every later
    # read (GET, start_run) sees them. prune_dead_edges is a no-op when validation
    # short-circuited on a cycle / missing subgraph, so a hard error never prunes.
    b = GraphBuilder(func=partial(get_subgraph_def, db, MOCK_USER_ID), ref_check_func=partial(ref_exists, db=db, user_id=MOCK_USER_ID), user_nodes_dict=build_nodes_dict(db, user_id=MOCK_USER_ID))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    b._bindings = default_binding_pool(graph_def.resources)   # default store + user overrides, mirroring runtime graph_executor
    validation_errors, warnings = _validate(b)
    if b.prune_dead_edges():
        graph_def.edges = b._edges
        b = GraphBuilder(func=partial(get_subgraph_def, db, MOCK_USER_ID), ref_check_func=partial(ref_exists, db=db, user_id=MOCK_USER_ID), user_nodes_dict=build_nodes_dict(db, user_id=MOCK_USER_ID))
        b._nodes = graph_def.nodes
        b._edges = graph_def.edges
        validation_errors, warnings = _validate(b)
    valid = not validation_errors

    row = graphs_repo.update_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id, name=body.name, graph_def=graph_def)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    return {"id": row.id, "name": row.name, "edges": row.edges, "valid": valid, "validation_errors": validation_errors, "warnings": warnings}


@router.delete("/{graph_id}", status_code=204)
def delete_graph(graph_id: str, db: Session = Depends(get_db)):
    if not graphs_repo.delete_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id):
        raise HTTPException(status_code=404, detail="Graph not found")
