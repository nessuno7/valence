"""HTTP-auth (kind="http_auth") credential-store coverage — the analog of
test_cloud_bindings.py sections 1–2, scoped to the API endpoint + encryption only
(NOT the resolver / a binding used inside a real graph):

  1. credential store   — repo encrypts the type-specific secret field at rest; the
                          config getter decrypts for the owner alone. The secret lives
                          inside the JSONB AuthConfig blob, so the field encrypted is
                          SECRET_FIELD[type] — checked across all four auth types.
  2. /resources/http-auth — create (alias + plaintext config) / list / delete never
                          leak the secret, even though the ORM row carries it.

Fixtures (`db`, `client`) come from tests/conftest.py; a valid
CREDENTIALS_ENCRYPTION_KEY must be in the environment (the test target sets one).
"""
import pytest

from app.core.security import decrypt
from app.db.repositories.resources import http_auth as repo
from app.workflow_engine.dev.http_schemas import (
    SECRET_FIELD,
    BearerAuth,
    BasicAuth,
    ApiKeyAuth,
    DigestAuth,
    OAuth2Auth,
)

USER = "user_dev_001"      # == MOCK_USER_ID
OTHER = "user_other"

# One representative of each auth type, paired with the plaintext secret it carries.
_AUTHS = [
    (BearerAuth(token="tok-secret"),                       "tok-secret"),
    (BasicAuth(username="alice", password="pw-secret"),    "pw-secret"),
    (ApiKeyAuth(key="key-secret", name="X-API-Key"),       "key-secret"),
    (DigestAuth(username="bob", password="dg-secret"),     "dg-secret"),
    (OAuth2Auth(token_url="https://issuer/token", client_id="cid",
                client_secret="cs-secret"),                "cs-secret"),
]


# ─────────────────────────────────────────────────────────────────────────────
# 1. credential store — ciphertext at rest + owner-scoped config getter
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("config, secret", _AUTHS, ids=lambda p: getattr(p, "type", ""))
def test_http_repo_stores_ciphertext_not_plaintext(db, config, secret):
    row = repo.save_http_auth(db, user_id=USER, name="cred", config=config)
    field = SECRET_FIELD[config.type]
    stored = getattr(row.configs, field)
    assert stored != secret                       # the secret field is ciphertext at rest
    assert decrypt(stored) == secret
    assert row.type == config.type                # denormalised type kept from the blob


def test_http_non_secret_fields_stay_plaintext(db):
    row = repo.save_http_auth(
        db, user_id=USER, name="basic-cred",
        config=BasicAuth(username="alice", password="pw-secret"),
    )
    assert row.configs.username == "alice"        # non-secret field untouched
    assert row.configs.password != "pw-secret"    # secret field encrypted


@pytest.mark.parametrize("config, secret", _AUTHS, ids=lambda p: getattr(p, "type", ""))
def test_http_config_getter_decrypts_for_owner_only(db, config, secret):
    row = repo.save_http_auth(db, user_id=USER, name="cred", config=config)
    field = SECRET_FIELD[config.type]

    got = repo.get_http_auth_config(db, id=row.id, user_id=USER)
    assert getattr(got, field) == secret          # owner gets plaintext back

    assert repo.get_http_auth_config(db, id=row.id, user_id=OTHER) is None   # user-scoped
    assert repo.get_http_auth(db, id=row.id, user_id=OTHER) is None


def test_http_list_is_user_scoped(db):
    repo.save_http_auth(db, user_id=USER, name="a", config=BearerAuth(token="t1"))
    repo.save_http_auth(db, user_id=USER, name="b", config=BearerAuth(token="t2"))
    repo.save_http_auth(db, user_id=OTHER, name="c", config=BearerAuth(token="t3"))
    rows = repo.list_http_auth(db, user_id=USER)
    assert len(rows) == 2
    assert all(r.user_id == USER for r in rows)


# ─────────────────────────────────────────────────────────────────────────────
# 2. /resources/http-auth — the secret never leaves the server
# ─────────────────────────────────────────────────────────────────────────────

def _create_body(name="GitHub token"):
    # alias + a PLAINTEXT discriminated auth config; the server encrypts it.
    return {"name": name, "config": {"type": "bearer", "token": "ghp_plaintext"}}


def test_router_http_auth_create_and_list_never_expose_secret(client):
    r = client.post("/resources/http-auth", json=_create_body())
    assert r.status_code == 200, r.text
    created = r.json()
    assert set(created) == {"id", "name", "type"}   # NO config / secret in the response
    assert created["name"] == "GitHub token"
    assert created["type"] == "bearer"
    assert "ghp_plaintext" not in r.text

    listed = client.get("/resources/http-auth").json()
    assert listed and all(set(c) == {"id", "name", "type"} for c in listed)
    assert "ghp_plaintext" not in client.get("/resources/http-auth").text


def test_router_http_auth_delete_round_trip(client):
    aid = client.post("/resources/http-auth", json=_create_body()).json()["id"]
    assert client.delete(f"/resources/http-auth/{aid}").status_code == 200
    assert client.get("/resources/http-auth").json() == []
    assert client.delete(f"/resources/http-auth/{aid}").status_code == 404   # gone


def test_router_http_auth_rejects_unknown_auth_type(client):
    # The discriminated union has no "oauth3" member → 422 before it ever hits the repo.
    r = client.post("/resources/http-auth", json={"name": "x", "config": {"type": "oauth3"}})
    assert r.status_code == 422, r.text
