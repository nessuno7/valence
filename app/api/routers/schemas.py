from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from app.db.session import get_db
from app.workflow_engine.builders.schema_builder import SchemaBuilder, Err, Ok, SchemaValidationError
from app.workflow_engine.schemas.catalog.registry import developer_schema_dict
from app.api.deps import MOCK_USER_ID
from app.db.repositories import schemas as repo

router = APIRouter(prefix="/schemas", tags=["graphs"])

class SchemaPayload(BaseModel):
    name: str
    fields: dict


def _check_structure(schemas_dict: dict[str, dict]) -> tuple[bool, list[str]]:
    # TODO: add graph builder
    b = SchemaBuilder(schemas_dict)
    match b.validate_schemas():
        case Ok():
            return True, []
        case Err(errors):
            return False, errors
        
def _check_single_schema(schemas_dict: dict[str, dict], name: str, raise_http: bool = True) -> tuple[bool, list[str]]:
    b = SchemaBuilder(schemas_dict)
    try:
        match b.validate_single_schema(name):
            case Ok():
                return True, []
            case Err(errors):
                return False, errors
    except SchemaValidationError as e:
        # Writes reject a bad direct field (422); reads pass raise_http=False so a
        # stored-but-broken schema still loads, flagged invalid.
        if raise_http:
            raise HTTPException(status_code=422, detail=e.errors)
        return False, e.errors

@router.post("/", status_code=201)
def create_schema(body: SchemaPayload, db: Session = Depends(get_db)):
    db_schema_dict = repo.get_schemas_dict(db=db, user_id=MOCK_USER_ID) #  dict[name, fields]
    dev_schema_dict = developer_schema_dict()
    if body.name in db_schema_dict or body.name in dev_schema_dict:
        raise HTTPException(status_code=409, detail=f"name '{body.name}' already exists")
    else:
        db_schema_dict[body.name] = body.fields
        valid, validation_errors = _check_single_schema(schemas_dict=db_schema_dict | dev_schema_dict, name=body.name) 
        row = repo.save_schema(db, user_id=MOCK_USER_ID, name = body.name, fields=body.fields) # as long as the name is unique I can save in db even if it is wrong

    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.get("/")
def list_schema(db: Session = Depends(get_db)):
    rows = repo.list_all_schemas(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "updated_at": r.updated_at} for r in rows]


# Declared before /{schema_id} so FastAPI doesn't capture "validate" as a schema id.
@router.get("/validate")
def validate_all_schemas(db: Session = Depends(get_db)):
    db_schema_dict = repo.get_schemas_dict(db=db, user_id=MOCK_USER_ID)
    dev_schema_dict = developer_schema_dict()
    valid, validation_errors = _check_structure(schemas_dict=db_schema_dict | dev_schema_dict)
    return {"valid": valid, "validation_errors": validation_errors}


# Declared before /{schema_id} so FastAPI doesn't capture "invalid" as a schema id.
@router.get("/invalid")
def list_invalid_schemas(db: Session = Depends(get_db)):
    """Names of the user's schemas that currently don't build — bad type specs,
    unknown refs, cycles, or anything downstream of those. Drives the red-border
    flagging in the schema graph."""
    db_schema_dict = repo.get_schemas_dict(db=db, user_id=MOCK_USER_ID)
    dev_schema_dict = developer_schema_dict()
    _valid, broken = SchemaBuilder(db_schema_dict | dev_schema_dict).get_correct_schemas()
    # dev schemas can't be broken; return only the user's own names.
    return {"invalid": [n for n in broken if n in db_schema_dict]}


@router.get("/{schema_id}")
def get_schema(schema_id: str, db: Session = Depends(get_db)):
    row = repo.get_schema_by_id(db, user_id=MOCK_USER_ID, id=schema_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"schema '{schema_id}' not found")

    db_schema_dict = repo.get_schemas_dict(db=db, user_id=MOCK_USER_ID) #  dict[name, fields]
    dev_schema_dict = developer_schema_dict()
    # raise_http=False: a stored-but-broken schema still loads, flagged invalid.
    valid, validation_errors = _check_single_schema(schemas_dict=db_schema_dict | dev_schema_dict, name=row.name, raise_http=False)

    return {"id": row.id, "name": row.name, "fields": row.fields, "valid": valid, "validation_errors": validation_errors}


@router.put("/{schema_id}")
def update_schema(schema_id: str, body: SchemaPayload, db: Session = Depends(get_db)):
    existing = repo.get_schema_by_id(db, user_id=MOCK_USER_ID, id=schema_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"schema '{schema_id}' not found")
    if body.name != existing.name:
        # Update is keyed by id and writes fields only — the stored name can't change.
        raise HTTPException(status_code=409, detail=f"cannot rename schema '{existing.name}' to '{body.name}': renaming is not supported")

    db_schema_dict = repo.get_schemas_dict(db=db, user_id=MOCK_USER_ID) #  dict[name, fields]
    dev_schema_dict = developer_schema_dict()
    db_schema_dict[body.name] = body.fields
    valid, validation_errors = _check_single_schema(schemas_dict=db_schema_dict | dev_schema_dict, name=body.name)

    row = repo.update_schema(db, user_id=MOCK_USER_ID, id=schema_id, fields=body.fields)
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.delete("/{schema_id}", status_code=204)
def delete_schema(schema_id: str, db: Session = Depends(get_db)):
    if not repo.delete_schema(db, user_id=MOCK_USER_ID, id=schema_id):
        raise HTTPException(status_code=404, detail=f"schema '{schema_id}' not found")
