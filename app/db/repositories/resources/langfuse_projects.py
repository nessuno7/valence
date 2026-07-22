
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import LangfuseProject
from ....core.security import encrypt, decrypt

def save_langproj_conn(
    db: Session,
    *,
    user_id: str,
    name: str,
    public_key: str,
    secret_key: str, # plaintext in; encrypted before it touches the row
    host: str,
    open_router_key: str
) -> LangfuseProject:
    row = LangfuseProject(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        host=host,
        public_key=public_key,
        secret_key_encrypted=encrypt(secret_key),
        open_router_key_encrypted = encrypt(open_router_key)
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_langproj_conn(db: Session, *, id: str, user_id: str) -> LangfuseProject | None:
    return db.execute(
        select(LangfuseProject).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()


def list_langproj_conns(db: Session, *, user_id: str) -> list[LangfuseProject]:
    return db.execute(
        select(LangfuseProject).filter_by(user_id=user_id)
    ).scalars().all()


def delete_langproj_conn(db: Session, *, id: str, user_id: str) -> bool:
    row = get_langproj_conn(db, id=id, user_id=user_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def get_connection_secret(db: Session, *, id: str, user_id: str) -> str | None:
    """Decrypt-on-read of the stored password. FOR THE RUNTIME BINDING RESOLVER
    ONLY — never call this from an API read path, or the secret leaks into a
    response. Returns None when the connection doesn't exist / isn't the user's."""
    row = get_langproj_conn(db, id=id, user_id=user_id)
    if row is None:
        return None
    return decrypt(row.secret_key_encrypted)

def get_open_router_key(db: Session, *, id: str, user_id: str) -> str | None:
    """Decrypt-on-read of the stored password. FOR THE RUNTIME BINDING RESOLVER
    ONLY — never call this from an API read path, or the secret leaks into a
    response. Returns None when the connection doesn't exist / isn't the user's."""
    row = get_langproj_conn(db, id=id, user_id=user_id)
    if row is None:
        return None
    return decrypt(row.open_router_key_encrypted)
