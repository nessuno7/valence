# CRUD endpoints for subgraph definitions
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from functools import partial

from app.db.session import get_db
from app.db.repositories import subgraphs as subgraphs_repo
from app.db.repositories.subgraphs import get_subgraph_def
from app.api.deps import MOCK_USER_ID
from app.api.routers._common import GraphPayload, validate_node_types
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef, SubgraphCycleError, SubgraphNotFoundError
from app.workflow_engine.builders.graphs.subgraph_builder import SubgraphBuilder
from app.workflow_engine.builders.graphs.base_builder import Err, OkSubgraph
from app.workflow_engine.builders.file_seeding import seed_graph
from app.workflow_engine.bindings.registry import ref_exists
from app.workflow_engine.bindings.cloud_store import get_graph_store
from app.workflow_engine.core.binding import default_binding_pool
from app.workflow_engine.nodes.materialize import build_nodes_dict, UnknownNodeTypeError
from app.workflow_engine.nodes.catalog import _fields_of
from app.workflow_engine.dev.nodes.base import BaseNode
router = APIRouter(prefix="/subgraphs", tags=["graphs"])


def _check_structure(graph_def: SubgraphDef, db:Session, nodes_dict: dict[str, type[BaseNode]], user_id:str=MOCK_USER_ID, root_id:str|None=None) -> tuple[OkSubgraph | Err, list[str]]:
    b = SubgraphBuilder(func=partial(get_subgraph_def, db, user_id), ref_check_func=partial(ref_exists, db=db, user_id=user_id), user_nodes_dict=nodes_dict)
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    b._bindings = default_binding_pool(graph_def.resources)   # default store + user overrides, mirroring runtime
    # Seed the graph's own id into the ancestor path so a direct self-reference is
    # caught on the first save (otherwise the self-edge only surfaces on the second
    # update, once the stored copy already contains it).
    seen = (root_id,) if root_id else ()
    # SubgraphBuilder.validate_with_errors is the recursive function, so the hard
    # errors are caught here at its top-level call (not inside the method). It returns
    # OkSubgraph|Err; warnings ride on the builder instance. The hard-error branches
    # carry no warnings.
    try:
        return b.validate_with_errors(seen), b._warnings
    except SubgraphCycleError as e:
        return Err([f"Subgraph cycle: {' -> '.join(e.cycle)}"]), []
    except SubgraphNotFoundError as e:
        return Err([f"Subgraph '{e.subgraph_id}' is missing — it may have been deleted"]), []


def _file_warnings(graph_def: SubgraphDef, db: Session, *, graph_id: str, nodes_dict: dict[str, type[BaseNode]], user_id: str = MOCK_USER_ID) -> list[str]:
    """Non-blocking readiness check: same file logic as the get_subgraph activity,
    but it collects warnings instead of raising. Kept OUT of validation_errors so a
    missing/expired upload never flips the subgraph invalid (mapping=None) — it's
    run-time readiness, not a structural defect. Stale rows are pruned (mirrors the
    GET /files endpoint) so a re-upload is requested cleanly."""

    # Check readiness against the graph's own store (default or the user's override).
    store = get_graph_store(graph_def.resources, user_id)
    try:
        warnings: list[str] = seed_graph(
                                db=db,
                                client=store,
                                graph_def=graph_def,
                                graph_id=graph_id,
                                user_id=user_id,
                                nodes_dict=nodes_dict,
                                warning=True
                            )
    except UnknownNodeTypeError as e:
        raise HTTPException(status_code=422, detail=f"Unknown node type: '{e}'")
    return warnings


def _apply_validation(graph_def: SubgraphDef, validation: OkSubgraph | Err) -> list[str]:
    """Persist the resolved mapping on success / clear it on failure (mapping=None
    flags the subgraph invalid in storage). Returns the validation errors."""
    match validation:
        case OkSubgraph(internal_schema, internal_mapping):
            graph_def.mapping = internal_mapping
            frontend_dict = {}
            frontend_dict["input_ports"] = {}
            frontend_dict["output_slots"] = {}
            for port, model in internal_schema.external_input_ports.items():
                frontend_dict["input_ports"][port] = _fields_of(model)
            for slot, model in internal_schema.external_output_slots.items():
                frontend_dict["output_slots"][slot] = _fields_of(model)
            graph_def.frontend_fields = frontend_dict

            # TODO: add here the graph_def.sub_schema, which now will have the name of the schemas used (not the singular fields) 
            return []
        case Err(errors):
            graph_def.mapping = None
            return errors


@router.post("/", status_code=201)
def create_graph(body: GraphPayload, db: Session = Depends(get_db)):
    validate_node_types(body.nodes, build_nodes_dict(db, user_id=MOCK_USER_ID))
    graph_def = SubgraphDef(nodes=body.nodes, edges=body.edges, resources=body.resources)
    
    nodes_dict = build_nodes_dict(db, user_id=MOCK_USER_ID)
    validation, build_warnings = _check_structure(graph_def, db=db, nodes_dict=nodes_dict)
    validation_errors = _apply_validation(graph_def, validation)
    row = subgraphs_repo.save_graph(db, user_id=MOCK_USER_ID, name=body.name, graph_def=graph_def)
    # Uploads are keyed by the subgraph id, which only exists after save → check now.
    file_warnings = _file_warnings(graph_def, db, graph_id=row.id, nodes_dict=nodes_dict)
    warnings = build_warnings + file_warnings
    return {"id": row.id, "name": row.name, "valid": not validation_errors, "validation_errors": validation_errors, "warnings": warnings}


@router.get("/")
def list_graphs(db: Session = Depends(get_db)):
    rows = subgraphs_repo.list_graphs(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "created_at": r.created_at} for r in rows]


@router.get("/{graph_id}")
def get_graph(graph_id: str, db: Session = Depends(get_db)):
    row = subgraphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    graph_def = SubgraphDef(nodes=row.nodes, edges=row.edges, resources=row.resources)
    
    nodes_dict = build_nodes_dict(db, user_id=MOCK_USER_ID)
    validation, build_warnings = _check_structure(graph_def, db=db, root_id=graph_id, nodes_dict=nodes_dict)
    validation_errors = _apply_validation(graph_def, validation)
    file_warnings = _file_warnings(graph_def, db, graph_id=graph_id, nodes_dict=nodes_dict)

    warnings = build_warnings + file_warnings
    return {"id": row.id, "name": row.name, "nodes": row.nodes, "edges": row.edges, "created_at": row.created_at, "valid": not validation_errors, "validation_errors": validation_errors, "warnings": warnings}


@router.put("/{graph_id}")
def update_graph(graph_id: str, body: GraphPayload, db: Session = Depends(get_db)):
    validate_node_types(body.nodes, build_nodes_dict(db, user_id=MOCK_USER_ID))
    graph_def = SubgraphDef(nodes=body.nodes, edges=body.edges, resources=body.resources)
    
    nodes_dict = build_nodes_dict(db, user_id=MOCK_USER_ID)
    validation, build_warnings = _check_structure(graph_def, db=db, root_id=graph_id, nodes_dict=nodes_dict)
    validation_errors = _apply_validation(graph_def, validation)

    row = subgraphs_repo.update_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id, name=body.name, graph_def=graph_def)
    if row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    file_warnings = _file_warnings(graph_def, db, graph_id=graph_id, nodes_dict=nodes_dict)
    warnings = build_warnings + file_warnings
    return {"id": row.id, "name": row.name, "valid": not validation_errors, "validation_errors": validation_errors, "warnings": warnings}


@router.delete("/{graph_id}", status_code=204)
def delete_graph(graph_id: str, db: Session = Depends(get_db)):
    if not subgraphs_repo.delete_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id):
        raise HTTPException(status_code=404, detail="Graph not found")
