"""Shared CRUD for the graph-shaped definition tables (graph_definitions and
subgraph_definitions).

The two rows are identical except a subgraph also carries a nullable `mapping`.
So each helper takes the ORM model plus the JSON-dumped definition, and writes
`mapping` only when the dump provides it (graph defs have no such key).
"""
import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session


def save(db: Session, model: type, *, user_id: str, name: str, dumped: dict, webhook_secret: str | None = None):
    cols = dict(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        nodes=dumped["nodes"],
        edges=dumped["edges"],
        resources=dumped["resources"]
    )
    if webhook_secret is not None:               # only graph defs pass this; subgraphs have no such column
        cols["webhook_secret"] = webhook_secret
    if "mapping" in dumped:                      # subgraph defs carry a mapping; graphs don't
        cols["mapping"] = dumped["mapping"]
    if "frontend_fields" in dumped:
         cols["frontend_fields"] = dumped["frontend_fields"]

    row = model(**cols)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get(db: Session, model: type, *, user_id: str, graph_id: str):
    return db.execute(
        select(model).filter_by(id=graph_id, user_id=user_id)
    ).scalar_one_or_none()


def list_all(db: Session, model: type, *, user_id: str):
    return db.execute(
        select(model).filter_by(user_id=user_id)
    ).scalars().all()


def collection_version(db: Session, model: type, *, user_id: str) -> tuple[int, object]:
    """Cheap (count, max(updated_at)) for a user's rows — a fingerprint that
    changes on any insert/update/delete, without loading the rows. Used to build
    a catalog ETag so unchanged palettes skip the full rebuild (HTTP 304)."""
    return db.execute(
        select(func.count(model.id), func.max(model.updated_at))
        .filter_by(user_id=user_id)
    ).one()


def update(db: Session, model: type, *, user_id: str, graph_id: str, name: str, dumped: dict):
    row = get(db, model, user_id=user_id, graph_id=graph_id)
    if row is None:
        return None
    row.name = name
    row.nodes = dumped["nodes"]
    row.edges = dumped["edges"]
    row.resources = dumped["resources"]
    if "mapping" in dumped:
        row.mapping = dumped["mapping"]
    if "frontend_fields" in dumped:
        row.frontend_fields = dumped["frontend_fields"]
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
