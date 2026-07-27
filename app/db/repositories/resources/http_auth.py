"""CRUD for the HTTP-auth credential store.

Every row is user-scoped. The type-specific secret sub-field of the AuthConfig
(see SECRET_FIELD) is encrypted on write (core.security) and is NEVER returned by
the ordinary read paths — only `get_http_auth_config`, used by the runtime binding
resolver, decrypts it.

Mirrors db_connections.py / cloud_services.py — the credential tables are
deliberately parallel. The one difference: the secret lives inside the JSONB
AuthConfig blob (heterogeneous auth types) rather than a dedicated column, so
encrypt/decrypt targets `SECRET_FIELD[type]` instead of a fixed attribute.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import HttpRequestAuth
from ....core.security import encrypt, decrypt
from ....workflow_engine.dev.http_schemas import AuthConfig, SECRET_FIELD


def save_http_auth(
    db: Session,
    *,
    user_id: str,
    name: str,
    config: AuthConfig,          # plaintext secret in; encrypted before it touches the row
) -> HttpRequestAuth:
    field = SECRET_FIELD[config.type]
    stored = config.model_copy(update={field: encrypt(getattr(config, field))})
    row = HttpRequestAuth(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        type=config.type,        # kept from the blob so the dropdown can filter without deserializing
        configs=stored,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_http_auth(db: Session, *, id: str, user_id: str) -> HttpRequestAuth | None:
    return db.execute(
        select(HttpRequestAuth).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()


def list_http_auth(db: Session, *, user_id: str) -> list[HttpRequestAuth]:
    return db.execute(
        select(HttpRequestAuth).filter_by(user_id=user_id)
    ).scalars().all()


def delete_http_auth(db: Session, *, id: str, user_id: str) -> bool:
    row = get_http_auth(db, id=id, user_id=user_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def get_http_auth_config(db: Session, *, id: str, user_id: str) -> AuthConfig | None:
    """Decrypt-on-read of the stored auth config. FOR THE RUNTIME BINDING RESOLVER
    ONLY — never call this from an API read path, or the secret leaks into a
    response. Returns None when the row doesn't exist / isn't the user's."""
    row = get_http_auth(db, id=id, user_id=user_id)
    if row is None:
        return None
    cfg = row.configs
    field = SECRET_FIELD[cfg.type]
    return cfg.model_copy(update={field: decrypt(getattr(cfg, field))})
