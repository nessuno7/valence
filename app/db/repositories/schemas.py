import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from ..models import SchemaDefinition

def save_schema(db: Session, * , user_id: str, name: str, fields: dict):
    row = SchemaDefinition(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        fields=fields,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_schema_by_id(db: Session, *, user_id: str, id: str):
    return db.execute(
        select(SchemaDefinition).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()

def get_schema_by_name(db: Session, *, user_id: str, name: str):
    return db.execute(
        select(SchemaDefinition).filter_by(name=name, user_id=user_id)
    ).scalar_one_or_none()


def list_all_schemas(db: Session, *, user_id: str):
    return db.execute(
        select(SchemaDefinition).filter_by(user_id=user_id)
    ).scalars().all()


def get_schemas_dict(db: Session, *, user_id: str) -> dict[str, dict]:
    rows = list_all_schemas(db=db, user_id=user_id)
    return {row.name: row.fields for row in rows}

def collection_schema_version(db: Session, *, user_id: str) -> tuple[int, object]:
    """Cheap (count, max(updated_at)) for a user's rows — a fingerprint that
    changes on any insert/update/delete, without loading the rows. Used to build
    a catalog ETag so unchanged palettes skip the full rebuild (HTTP 304)."""
    return db.execute(
        select(func.count(SchemaDefinition.id), func.max(SchemaDefinition.updated_at))
        .filter_by(user_id=user_id)
    ).one()


def update_schema(db: Session, *, user_id: str, id: str, fields: dict):
    row = get_schema_by_id(db, user_id=user_id, id=id) 
    if row is None:
        return None
    row.fields = fields
    db.commit()
    db.refresh(row)
    return row


def delete_schema(db: Session, *, user_id: str, id: str) -> bool:
    row = get_schema_by_id(db, user_id=user_id, id=id) 
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
