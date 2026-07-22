"""CRUD for the database-connection credential store.

Every row is user-scoped. The plaintext password is encrypted on write
(core.security) and is NEVER returned by the ordinary read paths — only
`get_connection_secret`, used by the runtime binding resolver, decrypts it.
"""
from typing import Any

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import DatabaseConnection
from ...enums import Dialect
from ....core.security import encrypt, decrypt

def save_db_conn(
    db: Session,
    *,
    user_id: str,
    name: str,
    dialect: Dialect,
    host: str,
    database: str,
    username: str,
    password: str,                          # plaintext in; encrypted before it touches the row
    port: int | None = None,
    options: dict[str, Any] | None = None,
) -> DatabaseConnection:
    row = DatabaseConnection(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        dialect_driver=Dialect(dialect).sqlalchemy_name,   # "postgresql" -> "postgresql+asyncpg"
        host=host,
        port=port,
        database=database,
        username=username,
        password_encrypted=encrypt(password),
        options=options,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_db_conn(db: Session, *, id: str, user_id: str) -> DatabaseConnection | None:
    return db.execute(
        select(DatabaseConnection).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()


def list_db_conns(db: Session, *, user_id: str) -> list[DatabaseConnection]:
    return db.execute(
        select(DatabaseConnection).filter_by(user_id=user_id)
    ).scalars().all()


def delete_db_conn(db: Session, *, id: str, user_id: str) -> bool:
    row = get_db_conn(db, id=id, user_id=user_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def get_connection_secret(db: Session, *, id: str, user_id: str) -> str | None:
    """Decrypt-on-read of the stored password. FOR THE RUNTIME BINDING RESOLVER
    ONLY — never call this from an API read path, or the secret leaks into a
    response. Returns None when the connection doesn't exist / isn't the user's."""
    row = get_db_conn(db, id=id, user_id=user_id)
    if row is None:
        return None
    return decrypt(row.password_encrypted)
