from sqlalchemy.orm import Session

from app.db.models import GraphDefinition
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.db.repositories import _graph_crud as crud


def save_graph(db: Session, *, user_id: str, name: str, graph_def: GraphDef) -> GraphDefinition:
    return crud.save(db, GraphDefinition, user_id=user_id, name=name, dumped=graph_def.model_dump(mode="json"))


def get_graph(db: Session, *, user_id: str, graph_id: str) -> GraphDefinition | None:
    return crud.get(db, GraphDefinition, user_id=user_id, graph_id=graph_id)


def list_graphs(db: Session, *, user_id: str) -> list[GraphDefinition]:
    return crud.list_all(db, GraphDefinition, user_id=user_id)


def update_graph(db: Session, *, user_id: str, graph_id: str, name: str, graph_def: GraphDef) -> GraphDefinition | None:
    return crud.update(db, GraphDefinition, user_id=user_id, graph_id=graph_id, name=name, dumped=graph_def.model_dump(mode="json"))


def delete_graph(db: Session, *, user_id: str, graph_id: str) -> bool:
    return crud.delete(db, GraphDefinition, user_id=user_id, graph_id=graph_id)
