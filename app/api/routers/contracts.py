from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from app.db.session import get_db
from app.workflow_engine.builders.schema_builder import SchemaBuilder
from app.workflow_engine.schemas.registry import developer_schema_dict
from app.workflow_engine.contracts.registry import developer_contracts_dict
from app.api.deps import MOCK_USER_ID
from app.db.repositories import contracts as repo
from app.db.repositories import schemas as schema_repo

router = APIRouter(prefix="/contracts", tags=["graphs"])

class ContractPayload(BaseModel):
    name: str # unique name so must check its existence
    input_ports: dict
    output_slots: dict
    config_schema: str | None = None   # None when the contract takes no config


def _valid_schema_names(db: Session) -> set[str]:
    # The schema namespace a contract may reference: every dev schema plus the
    # user's schemas that currently build cleanly. A broken/unknown schema is
    # excluded, so a contract pointing at it is flagged. Read from the request db
    # (same session as the write), mirroring GET /schemas/invalid.
    all_schemas = schema_repo.get_schemas_dict(db, user_id=MOCK_USER_ID) | developer_schema_dict()
    valid, _broken = SchemaBuilder(all_schemas).get_correct_schemas()
    return set(valid)


def _check_dict(dict_: dict[str, str], known: set[str], errors: list[str], label: str):
    # port/slot values are bare schema names — must resolve to a known valid schema.
    for port, schema_name in dict_.items():
        if schema_name not in known:
            errors.append(f"{label} '{port}' references unknown schema '{schema_name}'")


def _check_structure(input_ports: dict[str, str], output_slots: dict[str, str], config_schema: str | None, db: Session) -> tuple[bool, list[str]]:
    known = _valid_schema_names(db)
    errors: list[str] = []

    _check_dict(input_ports, known, errors, "input port")
    _check_dict(output_slots, known, errors, "output slot")
    # config_schema is optional: None/"" means the contract takes no config.
    if config_schema and config_schema not in known:
        errors.append(f"config_schema references unknown schema '{config_schema}'")

    return (not errors, errors)

@router.post("/", status_code=201)
def create_contract(body: ContractPayload, db: Session = Depends(get_db)):
    contracts_dict = repo.get_contract_dict(db, user_id=MOCK_USER_ID)
    dev_contracts_dict = developer_contracts_dict()
    if body.name in contracts_dict or body.name in dev_contracts_dict:
        raise HTTPException(status_code=409, detail=f"name '{body.name}' already exists")
    else:
        valid, validation_errors = _check_structure(input_ports=body.input_ports, output_slots = body.output_slots, config_schema=body.config_schema, db=db)
        row = repo.save_contract(db, user_id=MOCK_USER_ID, name = body.name, input_ports=body.input_ports, output_slots = body.output_slots, config_schema=body.config_schema) # as long as the name is unique I can save in db even if it is wrong

    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.get("/")
def list_contract(db: Session = Depends(get_db)):
    rows = repo.list_all_contracts(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "updated_at": r.updated_at} for r in rows]



@router.get("/validate")
def validate_all_contracts(db: Session = Depends(get_db)):
    db_contract_dict = repo.get_contract_dict(db=db, user_id=MOCK_USER_ID)
    errors: dict[str, list[str]] = {} # contract name, list of errors
    for contract_name, contract_dict in db_contract_dict.items():
        _, more_errors = _check_structure(input_ports=contract_dict["input_ports"], output_slots=contract_dict["output_slots"], config_schema=contract_dict["config_schema"], db=db)
        if more_errors:
            errors[contract_name] = more_errors
    return {"valid": not errors, "invalid": errors}


@router.get("/{contract_id}")
def get_contract(contract_id: str, db: Session = Depends(get_db)):
    row = repo.get_contract_by_id(db, user_id=MOCK_USER_ID, id=contract_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"contract '{contract_id}' not found")

    # _check_structure never raises — a stored-but-broken contract still loads, flagged invalid.
    valid, validation_errors = _check_structure(
        input_ports=row.input_ports, output_slots=row.output_slots,
        config_schema=row.config_schema, db=db,
    )
    return {
        "id": row.id, "name": row.name,
        "input_ports": row.input_ports, "output_slots": row.output_slots,
        "config_schema": row.config_schema,
        "valid": valid, "validation_errors": validation_errors,
    }


@router.put("/{contract_id}")
def update_contract(contract_id: str, body: ContractPayload, db: Session = Depends(get_db)):
    existing = repo.get_contract_by_id(db, user_id=MOCK_USER_ID, id=contract_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"contract '{contract_id}' not found")
    if body.name != existing.name:
        # Update is keyed by id; the stored name can't change.
        raise HTTPException(status_code=409, detail=f"cannot rename contract '{existing.name}' to '{body.name}': renaming is not supported")

    valid, validation_errors = _check_structure(
        input_ports=body.input_ports, output_slots=body.output_slots,
        config_schema=body.config_schema, db=db,
    )
    row = repo.update_contract(
        db, user_id=MOCK_USER_ID, id=contract_id,
        input_ports=body.input_ports, output_slots=body.output_slots, config_schema=body.config_schema,
    )
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.delete("/{contract_id}", status_code=204)
def delete_contract(contract_id: str, db: Session = Depends(get_db)):
    if not repo.delete_contract(db, user_id=MOCK_USER_ID, id=contract_id):
        raise HTTPException(status_code=404, detail=f"contract '{contract_id}' not found")
