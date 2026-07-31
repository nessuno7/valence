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
    # Encrypt every secret field this type declares, skipping any that are None
    # (oauth2_authcode's tokens are absent until the user completes the login).
    stored = config.model_copy(update={
        f: encrypt(getattr(config, f))
        for f in SECRET_FIELD[config.type]
        if getattr(config, f) is not None
    })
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
    return cfg.model_copy(update={
        f: decrypt(getattr(cfg, f))
        for f in SECRET_FIELD[cfg.type]
        if getattr(cfg, f) is not None
    })


def set_pending_login(
    db: Session, *, id: str, user_id: str, state: str, code_verifier: str
) -> HttpRequestAuth | None:
    """Stash the in-flight PKCE verifier + CSRF state on an oauth2_authcode row before
    redirecting the user to the provider. Reassigns `configs` (not an in-place mutation)
    so SQLAlchemy actually emits the UPDATE — the column is a Pydantic model whose
    attribute writes the ORM can't see."""
    row = get_http_auth(db, id=id, user_id=user_id)
    if row is None:
        return None
    row.configs = row.configs.model_copy(update={"state": state, "code_verifier": code_verifier})
    db.commit()
    db.refresh(row)
    return row


def get_http_auth_by_state(db: Session, *, state: str) -> HttpRequestAuth | None:
    """Find the oauth2_authcode row awaiting `state`. The OAuth callback arrives with no
    user context, so the (random, unique) state is the only correlator. Scanned in
    Python because the state lives inside the JSON blob."""
    rows = db.execute(
        select(HttpRequestAuth).filter_by(type="oauth2_authcode")
    ).scalars().all()
    return next((r for r in rows if r.configs.state == state), None)


def save_oauth_tokens(
    db: Session, *, id: str, user_id: str,
    access_token: str, refresh_token: str | None, expires_at: float | None,
) -> HttpRequestAuth | None:
    """Persist tokens from the callback / a refresh and clear the in-flight login state.
    Encrypts the tokens at rest and reassigns `configs` (see set_pending_login)."""
    row = get_http_auth(db, id=id, user_id=user_id)
    if row is None:
        return None
    row.configs = row.configs.model_copy(update={
        "access_token": encrypt(access_token),
        "refresh_token": encrypt(refresh_token) if refresh_token is not None else None,
        "expires_at": expires_at,
        "state": None,
        "code_verifier": None,
    })
    db.commit()
    db.refresh(row)
    return row
