from sqlalchemy.orm import Session

from app.db.models import SubgraphDefinition
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from app.db.repositories import _graph_crud as crud


def save_graph(db: Session, *, user_id: str, name: str, graph_def: SubgraphDef) -> SubgraphDefinition:
    return crud.save(db, SubgraphDefinition, user_id=user_id, name=name, dumped=graph_def.model_dump(mode="json"))


def get_graph(db: Session, *, user_id: str, graph_id: str) -> SubgraphDefinition | None:
    return crud.get(db, SubgraphDefinition, user_id=user_id, graph_id=graph_id)


def list_graphs(db: Session, *, user_id: str) -> list[SubgraphDefinition]:
    return crud.list_all(db, SubgraphDefinition, user_id=user_id)


def collection_version(db: Session, *, user_id: str) -> tuple[int, object]:
    """(count, max(updated_at)) fingerprint of the user's subgraphs — for the
    /node-types ETag (the palette's dynamic half changes only when these do)."""
    return crud.collection_version(db, SubgraphDefinition, user_id=user_id)


def update_graph(db: Session, *, user_id: str, graph_id: str, name: str, graph_def: SubgraphDef) -> SubgraphDefinition | None:
    return crud.update(db, SubgraphDefinition, user_id=user_id, graph_id=graph_id, name=name, dumped=graph_def.model_dump(mode="json"))


def delete_graph(db: Session, *, user_id: str, graph_id: str) -> bool:
    return crud.delete(db, SubgraphDefinition, user_id=user_id, graph_id=graph_id)


def get_subgraph_def(db: Session, user_id: str, graph_id: str) -> SubgraphDef | None:
    """Typed fetch for builders: returns a SubgraphDef (nodes/edges/mapping coerced
    from the stored JSON) rather than the raw ORM row. Positional args so it can be
    partial-applied as func(subgraph_id)."""
    row = get_graph(db, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    return SubgraphDef(nodes=row.nodes, edges=row.edges, resources=row.resources, mapping=row.mapping)
