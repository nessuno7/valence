# app/api/routers/db_connections.py
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.api.deps import MOCK_USER_ID
from app.db.session import get_db
from app.db.repositories import db_connections as repo
from app.db.models import DatabaseConnection
from pydantic import BaseModel
from typing import Any
from enum import Enum


class DbPayload(BaseModel):
    id: str       # uuid; the ResourceRef target
    name: str
    dialect_driver: str      # "postgresql+asyncpg", "mysql+pymysql", ...
    host: str
    port: int           # None -> driver default
    database: str
    username: str
    password_encrypted: str # encrypted password
    options: dict[str, Any] | None = None, # carries other info

router = APIRouter(prefix="/db-connections", tags=["db-connections"])

@router.post("")                    # register a new DB
def create(body: DbPayload, db: Session = Depends(get_db)):
    return repo.create(db, user_id=MOCK_USER_ID, **body.model_dump())

@router.get("")                     # dropdown list — id + name + metadata, NO password
def list_(db: Session = Depends(get_db)):
    return repo.list_(db, user_id=MOCK_USER_ID)

@router.delete("/{conn_id}")
def delete(conn_id: str, db: Session = Depends(get_db)):
    if not repo.delete(db, user_id=MOCK_USER_ID, conn_id=conn_id):
        raise HTTPException(404, "Connection not found")