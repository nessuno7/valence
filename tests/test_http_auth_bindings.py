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
    OAuth2LoginAuth,
)

USER = "user_dev_001"      # == MOCK_USER_ID
OTHER = "user_other"

# One representative of each auth type. A type may declare >1 secret field
# (oauth2_authcode: client_secret + both tokens); the tests iterate SECRET_FIELD so
# the plaintext to compare against is read off each config field directly.
_AUTHS = [
    BearerAuth(token="tok-secret"),
    BasicAuth(username="alice", password="pw-secret"),
    ApiKeyAuth(key="key-secret", name="X-API-Key"),
    DigestAuth(username="bob", password="dg-secret"),
    OAuth2Auth(token_url="https://issuer/token", client_id="cid", client_secret="cs-secret"),
    OAuth2LoginAuth(authorization_url="https://issuer/authorize", token_url="https://issuer/token",
                    client_id="cid", client_secret="cs-secret",
                    access_token="at-secret", refresh_token="rt-secret"),
]


# ─────────────────────────────────────────────────────────────────────────────
# 1. credential store — ciphertext at rest + owner-scoped config getter
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("config", _AUTHS, ids=lambda p: p.type)
def test_http_repo_stores_ciphertext_not_plaintext(db, config):
    row = repo.save_http_auth(db, user_id=USER, name="cred", config=config)
    for field in SECRET_FIELD[config.type]:
        plain = getattr(config, field)
        if plain is None:
            continue                              # unset secret (e.g. no tokens yet)
        stored = getattr(row.configs, field)
        assert stored != plain                    # ciphertext at rest
        assert decrypt(stored) == plain           # round-trips to the original
    assert row.type == config.type                # denormalised type kept from the blob


def test_http_non_secret_fields_stay_plaintext(db):
    row = repo.save_http_auth(
        db, user_id=USER, name="basic-cred",
        config=BasicAuth(username="alice", password="pw-secret"),
    )
    assert row.configs.username == "alice"        # non-secret field untouched
    assert row.configs.password != "pw-secret"    # secret field encrypted


@pytest.mark.parametrize("config", _AUTHS, ids=lambda p: p.type)
def test_http_config_getter_decrypts_for_owner_only(db, config):
    row = repo.save_http_auth(db, user_id=USER, name="cred", config=config)

    got = repo.get_http_auth_config(db, id=row.id, user_id=USER)
    for field in SECRET_FIELD[config.type]:
        assert getattr(got, field) == getattr(config, field)   # owner gets plaintext back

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
    assert set(created) == {"id", "name", "type", "status"}   # NO config / secret in the response
    assert created["name"] == "GitHub token"
    assert created["type"] == "bearer"
    assert created["status"] is None                # status only set for oauth2_authcode
    assert "ghp_plaintext" not in r.text

    listed = client.get("/resources/http-auth").json()
    assert listed and all(set(c) == {"id", "name", "type", "status"} for c in listed)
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


# ─────────────────────────────────────────────────────────────────────────────
# 3. oauth2_authcode (user login) — token store + authorize/callback endpoints
# ─────────────────────────────────────────────────────────────────────────────
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse


def _login_config(token_url="https://issuer/token"):
    return {
        "type": "oauth2_authcode",
        "authorization_url": "https://issuer/authorize",
        "token_url": token_url,
        "client_id": "cid",
        "client_secret": "cs-secret",
        "scope": "read:data",
    }


def test_save_oauth_tokens_round_trip(db):
    from app.workflow_engine.dev.http_schemas import OAuth2LoginAuth
    row = repo.save_http_auth(
        db, user_id=USER, name="login",
        config=OAuth2LoginAuth(authorization_url="https://a/authorize", token_url="https://a/token",
                               client_id="cid", client_secret="cs"),
    )
    assert row.configs.access_token is None                       # no tokens before login

    repo.save_oauth_tokens(db, id=row.id, user_id=USER,
                           access_token="at", refresh_token="rt", expires_at=123.0)

    got = repo.get_http_auth_config(db, id=row.id, user_id=USER)  # decrypts
    assert (got.access_token, got.refresh_token, got.expires_at) == ("at", "rt", 123.0)
    assert repo.get_http_auth(db, id=row.id, user_id=USER).configs.access_token != "at"   # ciphertext at rest


def test_pending_login_persists_and_is_found_by_state(db):
    from app.workflow_engine.dev.http_schemas import OAuth2LoginAuth
    row = repo.save_http_auth(
        db, user_id=USER, name="login",
        config=OAuth2LoginAuth(authorization_url="https://a/authorize", token_url="https://a/token",
                               client_id="cid", client_secret="cs"),
    )
    repo.set_pending_login(db, id=row.id, user_id=USER, state="st-123", code_verifier="ver-abc")

    found = repo.get_http_auth_by_state(db, state="st-123")
    assert found is not None and found.id == row.id
    assert found.configs.code_verifier == "ver-abc"
    assert repo.get_http_auth_by_state(db, state="nope") is None


def test_authorize_returns_provider_url_and_flags_needs_login(client):
    created = client.post("/resources/http-auth", json={"name": "login", "config": _login_config()}).json()
    assert created["status"] == "needs_login"                     # created without tokens

    r = client.get(f"/resources/http-auth/{created['id']}/authorize")
    assert r.status_code == 200, r.text
    q = parse_qs(urlparse(r.json()["authorize_url"]).query)
    assert q["response_type"] == ["code"]
    assert q["client_id"] == ["cid"]
    assert q["code_challenge_method"] == ["S256"] and q["code_challenge"]
    assert q["state"]                                             # a CSRF state was issued


class _AuthCodeTokenHandler(BaseHTTPRequestHandler):
    """A token endpoint for the authorization_code grant: 200 + access/refresh token."""
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.server.last_form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        body = json.dumps({"access_token": "at-new", "refresh_token": "rt-new",
                           "token_type": "Bearer", "expires_in": 3600}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def authcode_token_server():
    server = HTTPServer(("127.0.0.1", 0), _AuthCodeTokenHandler)
    server.last_form = None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}/token"
    server.shutdown()
    server.server_close()


def test_callback_exchanges_code_stores_tokens_and_connects(client, authcode_token_server):
    server, token_url = authcode_token_server
    aid = client.post("/resources/http-auth",
                      json={"name": "login", "config": _login_config(token_url)}).json()["id"]
    state = parse_qs(urlparse(client.get(f"/resources/http-auth/{aid}/authorize").json()["authorize_url"]).query)["state"][0]

    r = client.get("/resources/http-auth/callback",
                   params={"code": "the-code", "state": state}, follow_redirects=False)
    assert r.status_code in (302, 307)
    assert f"binding_connected={aid}" in r.headers["location"]

    # the exchange was a spec-shaped authorization_code POST with the PKCE verifier
    assert server.last_form["grant_type"] == "authorization_code"
    assert server.last_form["code"] == "the-code"
    assert server.last_form["code_verifier"]

    listed = {c["id"]: c for c in client.get("/resources/http-auth").json()}
    assert listed[aid]["status"] == "connected"                  # tokens now stored


def test_callback_with_unknown_state_redirects_to_error(client):
    r = client.get("/resources/http-auth/callback",
                   params={"code": "x", "state": "no-such-state"}, follow_redirects=False)
    assert r.status_code in (302, 307)
    assert "binding_error=invalid_state" in r.headers["location"]
