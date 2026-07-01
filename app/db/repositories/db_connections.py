from ..models import DatabaseConnection
from sqlalchemy.orm import Session
from typing import Any
from enum import StrEnum

"""
function needed (only working with the refernces):
save file ref
get file ref
"""

"""
id: str,       # uuid; the ResourceRef target
user_id: str,
name: str,
dialect_driver: str,      # "postgresql+asyncpg", "mysql+pymysql", ...
host: str,
port: int,           # None -> driver default
database: str,
username: str,
password_encrypted: str # encrypted password
options: dict[str, Any]) # json that carries other info

"""


class Dialect(StrEnum):
    POSTGRESQL = "postgresql"
    MYSQL      = "mysql"
    MSSQL      = "mssql"
    SQLITE     = "sqlite"

    @property
    def driver(self) -> str:                     # deployment detail, code-owned
        return {
            Dialect.POSTGRESQL: "asyncpg",
            Dialect.MYSQL:      "pymysql",
            Dialect.MSSQL:      "pyodbc",
            Dialect.SQLITE:     "",
        }[self]

    @property
    def sqlalchemy_name(self) -> str:            # what URL.create() wants
        return f"{self}+{self.driver}" if self.driver else str(self)

def save_db_conn(
    db: Session,
    *,
    id: str,       # uuid; the ResourceRef target
    user_id: str,
    name: str,
    dialect_driver: str,      # "postgresql+asyncpg", "mysql+pymysql", ...
    host: str,
    port: int,           # None -> driver default
    database: str,
    username: str,
    password_encrypted: str, # encrypted password
    options: dict[str, Any] | None = None, # carries other info
) -> DatabaseConnection:
    row = DatabaseConnection(
        id = id,      
        user_id = user_id,
        name = name,
        dialect_driver = dialect_driver,  
        host = host,
        port = port,
        database = database,
        username = username,
        password_encrypted = password_encrypted, 
        options = options, 
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_db_conn(db: Session, *, id: str, user_id: str) -> DatabaseConnection | None:
    return (
        db.query(DatabaseConnection)
        .filter_by(id=id, user_id=user_id) # filter only by is and user_id
        .first()
    )

def list_db_conn(db: Session, *, user_id: str) -> dict[str, str]: # id -> name
    """Distinct `uploaded` batch ids for this node, newest first (ordered by the
    most recent uploaded_at within each batch). Lets the reader walk batches
    latest -> oldest and pick the first intact one."""
    rows = (
        db.query(DatabaseConnection)
        .filter(
            user_id == user_id,
        )
        .all()
    )
    return {r.id: r.name for r in rows} # {"dr3ce4i6d" : "Sales Prod"}

def delete_db_by_id(db: Session, *, id: str, user_id: str) -> None:
    """Drop a single file row (any status). Used to clean a stale `uploaded` row
    whose object has expired/vanished from storage — caught at run start or on
    panel open. Idempotent: deleting an already-gone row is a no-op."""

    db.query(DatabaseConnection).filter_by(id=id, user_id=user_id).delete()
    db.commit()



