import uuid

from sqlalchemy import func
from sqlalchemy.orm import Session
from ..models import ContractDefinition

def save_contract(db: Session, * , user_id: str, name: str, input_ports: dict, output_slots:dict, config_schema:str):
    row = ContractDefinition(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        input_ports=input_ports,
        output_slots=output_slots,
        config_schema=config_schema,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_contract_by_id(db: Session, *, user_id: str, id: str):
    return (
        db.query(ContractDefinition)
        .filter_by(id=id, user_id=user_id)
        .first()
    )

def get_contract_by_name(db: Session, *, user_id: str, name: str):
    return (
        db.query(ContractDefinition)
        .filter_by(name=name, user_id=user_id)
        .first()
    ) 


def list_all_contracts(db: Session, *, user_id: str):
    return db.query(ContractDefinition).filter_by(user_id=user_id).all()


def get_schemas_dict(db: Session, *, user_id: str) -> dict[str, dict]:
    rows = list_all_contracts(db=db, user_id=user_id) # TODO: modify this
    return {row.name: row.fields for row in rows}

def collection_schema_version(db: Session, *, user_id: str) -> tuple[int, object]:
    """Cheap (count, max(updated_at)) for a user's rows — a fingerprint that
    changes on any insert/update/delete, without loading the rows. Used to build
    a catalog ETag so unchanged palettes skip the full rebuild (HTTP 304)."""
    return (
        db.query(func.count(ContractDefinition.id), func.max(ContractDefinition.updated_at))
        .filter_by(user_id=user_id)
        .one()
    )


def update_schema(db: Session, *, user_id: str, id: str, fields: dict):
    row = get_contract_by_id(db, user_id=user_id, id=id) 
    if row is None:
        return None
    row.fields = fields
    db.commit()
    db.refresh(row)
    return row


def delete_schema(db: Session, *, user_id: str, id: str) -> bool:
    row = get_contract_by_id(db, user_id=user_id, id=id) 
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True
