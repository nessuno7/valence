# app/api/routers/resources/http_auth.py
import base64
import hashlib
import secrets
import time
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import MOCK_USER_ID
from app.core.config import settings
from app.db.models import HttpRequestAuth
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
    # through a response even though the ORM row carries it. `type` labels the entry
    # in the injection dropdown; `status` drives the oauth2_authcode Login button.
    id: str
    name: str
    type: str
    status: str | None = None


def _to_read(row: HttpRequestAuth) -> HttpAuthRead:
    # `status` is only meaningful for the login flow: "connected" once tokens exist
    # (the stored values are ciphertext, so mere presence is enough — no decrypt),
    # else "needs_login". Other types have no login step, so status stays None.
    status = None
    if row.type == "oauth2_authcode":
        cfg = row.configs
        status = "connected" if (cfg.access_token or cfg.refresh_token) else "needs_login"
    return HttpAuthRead(id=row.id, name=row.name, type=row.type, status=status)


router = APIRouter(prefix="/http-auth", tags=["http-auth"])


def _redirect_uri() -> str:
    return f"{settings.api_base_url}/resources/http-auth/callback"


@router.post("", response_model=HttpAuthRead)   # register a new HTTP auth credential
def create(body: HttpAuthCreate, db: Session = Depends(get_db)):
    return _to_read(repo.save_http_auth(db, user_id=MOCK_USER_ID, name=body.name, config=body.config))


@router.get("", response_model=list[HttpAuthRead])   # dropdown list — metadata only, NO secret
def list_(db: Session = Depends(get_db)):
    return [_to_read(r) for r in repo.list_http_auth(db, user_id=MOCK_USER_ID)]


@router.delete("/{auth_id}")
def delete(auth_id: str, db: Session = Depends(get_db)):
    if not repo.delete_http_auth(db, id=auth_id, user_id=MOCK_USER_ID):
        raise HTTPException(404, "HTTP auth credential not found")
    return {"deleted": auth_id}


@router.get("/{auth_id}/authorize")
def authorize(auth_id: str, db: Session = Depends(get_db)):
    """Start (or restart) the login: stash a fresh PKCE verifier + CSRF state on the row
    and hand the browser the provider's authorization URL to redirect to."""
    cfg = repo.get_http_auth_config(db, id=auth_id, user_id=MOCK_USER_ID)
    if cfg is None or cfg.type != "oauth2_authcode":
        raise HTTPException(404, "OAuth login binding not found")

    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()
    ).rstrip(b"=").decode()
    repo.set_pending_login(db, id=auth_id, user_id=MOCK_USER_ID, state=state, code_verifier=verifier)

    params = {
        "response_type": "code",
        "client_id": cfg.client_id,
        "redirect_uri": _redirect_uri(),
        "scope": cfg.scope,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",   # ask Google-style providers for a refresh_token
        "prompt": "consent",
    }
    return {"authorize_url": f"{cfg.authorization_url}?{urlencode(params)}"}


@router.get("/callback")
def callback(code: str, state: str, db: Session = Depends(get_db)):
    """Provider redirect target: exchange the code for tokens, store them, bounce back to
    the frontend. No user context on this request — the row is found by its pending state."""
    row = repo.get_http_auth_by_state(db, state=state)
    if row is None:
        return RedirectResponse(f"{settings.frontend_url}/?binding_error=invalid_state")

    cfg = repo.get_http_auth_config(db, id=row.id, user_id=row.user_id)  # decrypts secret + verifier
    try:
        resp = httpx.post(cfg.token_url, data={
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _redirect_uri(),
            "client_id": cfg.client_id,
            "client_secret": cfg.client_secret,
            "code_verifier": cfg.code_verifier,
        })
        resp.raise_for_status()
        tok = resp.json()
    except Exception:
        return RedirectResponse(f"{settings.frontend_url}/?binding_error=token_exchange")

    expires_in = tok.get("expires_in")
    repo.save_oauth_tokens(
        db, id=row.id, user_id=row.user_id,
        access_token=tok["access_token"],
        refresh_token=tok.get("refresh_token"),
        expires_at=time.time() + expires_in if expires_in else None,
    )
    return RedirectResponse(f"{settings.frontend_url}/?binding_connected={row.id}")
