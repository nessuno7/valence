import uuid

from sqlalchemy.orm import Session
from app.db.models import SubgraphDefinition
from app.workflow_engine.core.subgraph_def import SubgraphDef, InternalMapping


def save_graph(db: Session, *, user_id: str, name: str, graph_def: SubgraphDef) -> SubgraphDefinition:
    dumped = graph_def.model_dump(mode="json")  # JSON-safe: sets -> lists for the JSON columns
    row = SubgraphDefinition(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        nodes=dumped["nodes"],
        edges=dumped["edges"],
        mapping = dumped["mapping"] # TODO: make sure that if is none then it actually save as null
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_graph(db: Session, *, user_id: str, graph_id: str) -> SubgraphDefinition | None:
    return (
        db.query(SubgraphDefinition)
        .filter_by(id=graph_id, user_id=user_id)
        .first()
    )


def list_valid_graphs(db: Session, *, user_id: str) -> list[str]:
    rows = db.query(SubgraphDefinition).filter_by(user_id=user_id).all()
    return [r.id for r in rows]

def get_subgraph_def(db: Session, user_id: str, graph_id: str) -> SubgraphDef | None:
    """Typed fetch for builders: returns a SubgraphDef (nodes/edges/mapping coerced
    from the stored JSON) rather than the raw ORM row. Positional args so it can be
    partial-applied as func(subgraph_id)."""
    row = get_graph(db, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    return SubgraphDef(nodes=row.nodes, edges=row.edges, mapping=row.mapping)


def list_graphs(db: Session, *, user_id: str) -> list[SubgraphDefinition]:
    return db.query(SubgraphDefinition).filter_by(user_id=user_id).all()


def update_graph(db: Session, *, user_id: str, graph_id: str, name: str, graph_def: SubgraphDef) -> SubgraphDefinition | None:
    row = get_graph(db, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    dumped = graph_def.model_dump(mode="json")  # JSON-safe: sets -> lists for the JSON columns
    row.name = name
    row.nodes = dumped["nodes"]
    row.edges = dumped["edges"]
    row.mapping = dumped["mapping"]

    db.commit()
    db.refresh(row)
    return row


def delete_graph(db: Session, *, user_id: str, graph_id: str) -> bool:
    row = get_graph(db, user_id=user_id, graph_id=graph_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True

