"""Shared CRUD for the graph-shaped definition tables (graph_definitions and
subgraph_definitions).

The two rows are identical except a subgraph also carries a nullable `mapping`.
So each helper takes the ORM model plus the JSON-dumped definition, and writes
`mapping` only when the dump provides it (graph defs have no such key).
"""
import uuid

from sqlalchemy.orm import Session


def save(db: Session, model: type, *, user_id: str, name: str, dumped: dict):
    cols = dict(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        nodes=dumped["nodes"],
        edges=dumped["edges"],
    )
    if "mapping" in dumped:                      # subgraph defs carry a mapping; graphs don't
        cols["mapping"] = dumped["mapping"]
    row = model(**cols)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get(db: Session, model: type, *, user_id: str, graph_id: str):
    return (
        db.query(model)
        .filter_by(id=graph_id, user_id=user_id)
        .first()
    )


def list_all(db: Session, model: type, *, user_id: str):
    return db.query(model).filter_by(user_id=user_id).all()


def update(db: Session, model: type, *, user_id: str, graph_id: str, name: str, dumped: dict):
    row = get(db, model, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    row.name = name
    row.nodes = dumped["nodes"]
    row.edges = dumped["edges"]
    if "mapping" in dumped:
        row.mapping = dumped["mapping"]
    db.commit()
    db.refresh(row)
    return row


def delete(db: Session, model: type, *, user_id: str, graph_id: str) -> bool:
    row = get(db, model, user_id=user_id, graph_id=graph_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
