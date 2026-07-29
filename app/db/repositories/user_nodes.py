import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..models import NodeUserDefinition


def save_node(db: Session, *, user_id: str, data: dict):
    row = NodeUserDefinition(id=str(uuid.uuid4()), user_id=user_id, **data)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_node_by_id(db: Session, *, user_id: str, id: str):
    return db.execute(
        select(NodeUserDefinition).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()

def get_node_by_name(db: Session, *, user_id: str, name: str):
    return db.execute(
        select(NodeUserDefinition).filter_by(name=name, user_id=user_id)
    ).scalar_one_or_none()


def list_all_nodes(db: Session, *, user_id: str):
    return db.execute(
        select(NodeUserDefinition).filter_by(user_id=user_id)
    ).scalars().all()


def get_nodes_dict(db: Session, *, user_id: str) -> dict[str, dict]: # dict[name, nodenode]
    rows = list_all_nodes(db=db, user_id=user_id) 
    return {row.name: {
        "type":row.type,
        "contract": row.contract,
        "label": row.label,
        "description": row.description,
        "config_labels": row.config_labels,
        "binding_kinds": row.binding_kinds,
        "code_submission": row.code_submission,
        "dev": row.dev,
        "supported_formats": row.supported_formats,
        "emitted_formats": row.emitted_formats,
    } for row in rows}


def collection_node_version(db: Session, *, user_id: str) -> tuple[int, object]:
    """Cheap (count, max(updated_at)) for a user's rows — a fingerprint that
    changes on any insert/update/delete, without loading the rows. Used to build
    a catalog ETag so unchanged palettes skip the full rebuild (HTTP 304)."""
    return db.execute(
        select(func.count(NodeUserDefinition.id), func.max(NodeUserDefinition.updated_at))
        .filter_by(user_id=user_id)
    ).one()


def update_node(db: Session, *, user_id: str, id: str, data: dict):
    row = get_node_by_id(db, user_id=user_id, id=id)
    if row is None:
        return None
    for key, value in data.items():
        setattr(row, key, value)
    db.commit()
    db.refresh(row)
    return row


def delete_node(db: Session, *, user_id: str, id: str) -> bool:
    row = get_node_by_id(db, user_id=user_id, id=id) 
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
