# app/api/routers/resources/http_auth.py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import MOCK_USER_ID
from app.db.session import get_db
from app.db.repositories.resources import http_auth as repo
from app.workflow_engine.dev.http_schemas import AuthConfig


class HttpAuthCreate(BaseModel):
    # What the client sends: a human `name` (the injection alias) plus the auth
    # config with a PLAINTEXT secret — encryption happens server-side
    # (repo.save_http_auth); ciphertext is never accepted from outside.
    name: str
    config: AuthConfig                     # discriminated union on `type`


class HttpAuthRead(BaseModel):
    # What we return. Deliberately NO `config` field, so the secret cannot leak
    # through a response even though the ORM row carries it. `type` is enough to
    # label the entry in the injection dropdown.
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    type: str


router = APIRouter(prefix="/http-auth", tags=["http-auth"])


@router.post("", response_model=HttpAuthRead)   # register a new HTTP auth credential
def create(body: HttpAuthCreate, db: Session = Depends(get_db)):
    return repo.save_http_auth(db, user_id=MOCK_USER_ID, name=body.name, config=body.config)


@router.get("", response_model=list[HttpAuthRead])   # dropdown list — metadata only, NO secret
def list_(db: Session = Depends(get_db)):
    return repo.list_http_auth(db, user_id=MOCK_USER_ID)


@router.delete("/{auth_id}")
def delete(auth_id: str, db: Session = Depends(get_db)):
    if not repo.delete_http_auth(db, id=auth_id, user_id=MOCK_USER_ID):
        raise HTTPException(404, "HTTP auth credential not found")
    return {"deleted": auth_id}
