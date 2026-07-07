# app/api/routers/resources/db_connections.py
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import MOCK_USER_ID
from app.db.session import get_db
from app.db.enums import Dialect
from app.db.repositories.resources import db_connections as repo


class DbConnectionCreate(BaseModel):
    # What the client sends. Note: a PLAINTEXT password — encryption happens
    # server-side (repo.save_db_conn); the client never encrypts, and the
    # ciphertext is never accepted from outside.
    name: str
    dialect: Dialect                       # allowlist; the "+driver" half is code-derived
    host: str
    database: str
    username: str
    password: str
    port: int | None = None                # None -> driver default
    options: dict[str, Any] | None = None


class DbConnectionRead(BaseModel):
    # What we return. Deliberately NO password / password_encrypted field, so the
    # secret cannot leak through a response even though the ORM row carries it.
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    dialect_driver: str
    host: str
    port: int | None
    database: str
    username: str
    options: dict[str, Any] | None


router = APIRouter(prefix="/db-connections", tags=["db-connections"])


@router.post("", response_model=DbConnectionRead)   # register a new DB
def create(body: DbConnectionCreate, db: Session = Depends(get_db)):
    return repo.save_db_conn(db, user_id=MOCK_USER_ID, **body.model_dump())


@router.get("", response_model=list[DbConnectionRead])   # dropdown list — metadata only, NO password
def list_(db: Session = Depends(get_db)):
    return repo.list_db_conns(db, user_id=MOCK_USER_ID)


@router.delete("/{conn_id}")
def delete(conn_id: str, db: Session = Depends(get_db)):
    if not repo.delete_db_conn(db, id=conn_id, user_id=MOCK_USER_ID):
        raise HTTPException(404, "Connection not found")
    return {"deleted": conn_id}
