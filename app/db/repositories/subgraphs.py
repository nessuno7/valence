import uuid

from sqlalchemy.orm import Session
from app.db.models import SubgraphDefinition
from app.workflow_engine.core.graph_def import SubgraphDef


def save_graph(db: Session, *, user_id: str, name: str, graph_def: SubgraphDef) -> GraphDefinition:
    dumped = graph_def.model_dump()
    row = GraphDefinition(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        nodes=dumped["nodes"],
        edges=dumped["edges"],
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_graph(db: Session, *, user_id: str, graph_id: str) -> GraphDefinition | None:
    return (
        db.query(GraphDefinition)
        .filter_by(id=graph_id, user_id=user_id)
        .first()
    )


def list_graphs(db: Session, *, user_id: str) -> list[GraphDefinition]:
    return db.query(GraphDefinition).filter_by(user_id=user_id).all()


def update_graph(db: Session, *, user_id: str, graph_id: str, name: str, graph_def: GraphDef) -> GraphDefinition | None:
    row = get_graph(db, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    dumped = graph_def.model_dump()
    row.name = name
    row.nodes = dumped["nodes"]
    row.edges = dumped["edges"]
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
