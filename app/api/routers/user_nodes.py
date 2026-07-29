from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel, field_validator
from app.db.session import get_db
from app.workflow_engine.nodes.registry import developer_nodes_dict, resolve_type, type_registry
from app.api.deps import MOCK_USER_ID
from app.api.routers._common import reject_dot
from app.db.repositories import user_nodes as repo
from app.workflow_engine.contracts.materialize import user_contracts
from app.workflow_engine.contracts.registry import developer_contracts_dict
from app.db.repositories.contracts import get_contract_by_name

router = APIRouter(prefix="/nodes", tags=["graphs"])

class NodeDefinitionPayload(BaseModel):
    name:str
    type:str
    contract:str
    label:str | None = None
    description: str | None = None
    config_labels: dict | None = None
    binding_kinds: dict | None = None
    code_submission: str | None = None   # required for every base type except LLM (see requires_code)
    dev: bool = False   # run code on the worker WITHOUT the docker sandbox (in-process)
    # File-format claims (file-ish families): override the base type's class attrs.
    supported_formats: list[str] | None = None   # exts accepted on file-typed inputs
    emitted_formats: list[str] | None = None     # exts the node may emit on file outputs

    # `name` is the graph-level node type string; resolve() splits it on '.' for the
    # base_subgraph.{id} convention, so it must be dot-free. `type` is validated against
    # the registry separately.
    @field_validator("name")
    @classmethod
    def _name_dot_free(cls, v: str) -> str:
        return reject_dot(v, "node name")


def _check_structure(
        body: NodeDefinitionPayload,
        db: Session,
        user_id: str
    ) -> tuple[bool, list[str]]:
    """
    name:str,
    type:str,
    contract:str,
    label:str, # gets inherited from base class type if None
    description: str | None,
    config_labels: dict | None, # get overidden to None if the node does ot accept a config
    binding_kinds: dict | None, # throws erros if given to a node that does not need it
    """

    errors: list[str] = []

    # 1 — the node type must resolve to a registered base class. Never raise: a
    #     stored-but-broken node still loads, flagged invalid (mirrors contracts).
    try:
        node_type = resolve_type(body.type)
    except KeyError:
        return (False, [f"type '{body.type}' is not a valid node type"])

    # 2 — the referenced contract must exist and build cleanly. Namespace = the
    #     user's valid contracts + the developer built-ins; only contracts that
    #     materialize appear here (a row referencing a broken schema won't).
    known = user_contracts(db, user_id) | developer_contracts_dict()
    if body.contract in known:
        # 3 — type-specific structural rules (empty input, required slots, bindings…).
        # check_structure reads format claims off `cls`, so stamp the payload's
        # overrides onto a throwaway subclass first — same shape materialize builds.
        ns = {
            k: getattr(body, k)
            for k in ("supported_formats", "emitted_formats")
            if getattr(body, k)
        }
        check_cls = type(body.name, (node_type,), ns) if ns else node_type
        errors = check_cls.check_structure(known[body.contract], body.binding_kinds or {})
    elif get_contract_by_name(db, user_id=user_id, name=body.contract) is None:
        errors.append(f"contract '{body.contract}' does not exist")
    else:
        errors.append(f"contract '{body.contract}' is invalid (references a broken schema or contract)")

    # 4 — every code-driven base type needs a snippet; only the LLM family is exempt.
    if node_type.requires_code and not body.code_submission:
        errors.append(f"node of type '{body.type}' requires a code submission")

    return (not errors, errors)


@router.post("/", status_code=201)
def create_node(body: NodeDefinitionPayload, db: Session = Depends(get_db)):
    nodes_dict = repo.get_nodes_dict(db, user_id=MOCK_USER_ID)
    dev_nodes_dict = developer_nodes_dict()
    if body.name in nodes_dict or body.name in dev_nodes_dict:
        raise HTTPException(status_code=409, detail=f"name '{body.name}' already exists")
    else:
        valid, validation_errors = _check_structure(
            body=body,
            db=db,
            user_id=MOCK_USER_ID
        )
        row = repo.save_node(db, user_id=MOCK_USER_ID, data=body.model_dump()) # as long as the name is unique I can save in db even if it is wrong

    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.get("/")
def list_node(db: Session = Depends(get_db)):
    rows = repo.list_all_nodes(db, user_id=MOCK_USER_ID)
    return [{"id": r.id, "name": r.name, "updated_at": r.updated_at} for r in rows]



@router.get("/base-types")
def list_base_types():
    # Base node classes a user may pick when creating a node (the @register_type
    # families). Read-only, static — the form's `type` dropdown reads this. Defined
    # before /{node_id} so the literal path isn't captured as a node id.
    # `requires_code` lets the frontend gate the code editor (True for every family
    # except LLM, whose execute is fixed); `code_instructions` is the guidance shown
    # beside that editor.
    return [
        {
            "type": t,
            "requires_code": resolve_type(t).requires_code,
            "code_instructions": resolve_type(t).code_instructions,
        }
        for t in sorted(type_registry.keys())
    ]


@router.get("/validate")
def validate_all_nodes(db: Session = Depends(get_db)):
    node_list = repo.list_all_nodes(db=db, user_id=MOCK_USER_ID)
    errors: dict[str, list[str]] = {} # node name, list of errors
    for node in node_list:
        body = NodeDefinitionPayload.model_validate(node, from_attributes=True)
        _, more_errors = _check_structure(body=body, db=db, user_id=MOCK_USER_ID)
        if more_errors:
            errors[node.name] = more_errors
    return {"valid": not errors, "invalid": errors}




@router.get("/{node_id}")
def get_node(node_id: str, db: Session = Depends(get_db)):
    row = repo.get_node_by_id(db, user_id=MOCK_USER_ID, id=node_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"node '{node_id}' not found")

    # _check_structure never raises — a stored-but-broken node still loads, flagged invalid.
    body = NodeDefinitionPayload.model_validate(row, from_attributes=True)
    valid, validation_errors = _check_structure(body=body, db=db, user_id=MOCK_USER_ID)
    return {
        "id": row.id, "name": row.name, "type": row.type, "contract": row.contract,
        "label": row.label, "description": row.description,
        "config_labels": row.config_labels, "binding_kinds": row.binding_kinds,
        "code_submission": row.code_submission, "dev": row.dev,
        "supported_formats": row.supported_formats, "emitted_formats": row.emitted_formats,
        "valid": valid, "validation_errors": validation_errors,
    }


@router.put("/{node_id}")
def update_node(node_id: str, body: NodeDefinitionPayload, db: Session = Depends(get_db)):
    existing = repo.get_node_by_id(db, user_id=MOCK_USER_ID, id=node_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"node '{node_id}' not found")
    if body.name != existing.name:
        # Update is keyed by id; the stored name can't change.
        raise HTTPException(status_code=409, detail=f"cannot rename node '{existing.name}' to '{body.name}': renaming is not supported")

    valid, validation_errors = _check_structure(body=body, db=db, user_id=MOCK_USER_ID)
    row = repo.update_node(db, user_id=MOCK_USER_ID, id=node_id, data=body.model_dump())
    return {"id": row.id, "name": row.name, "valid": valid, "validation_errors": validation_errors}


@router.delete("/{node_id}", status_code=204)
def delete_node(node_id: str, db: Session = Depends(get_db)):
    if not repo.delete_node(db, user_id=MOCK_USER_ID, id=node_id):
        raise HTTPException(status_code=404, detail=f"node '{node_id}' not found")
