"""OAuth2 client-credentials coverage for the http_auth binding resolver.

`get_access_token` (bindings/http_auth.py) is the client-credentials grant the
oauth2 branch of `_build_auth` runs before it attaches the Bearer. This exercises
it end to end against a REAL local token server (stdlib http.server on an ephemeral
port) — no mocks, no external IdP: it proves the resolver POSTs a well-formed
grant_type=client_credentials request (creds in the body, scope only when set) and
pulls `access_token` out of the token response. Runs everywhere; needs no creds.

The other half of the oauth2 branch — the one `Authorization: Bearer <token>` line
— can't be unit-tested here: `_build_auth` opens its own production `SessionLocal`,
so it never sees the in-memory test DB. It's covered by the live node test
(test_http_node_live.py::test_http_node_injects_oauth2_bearer_binding).
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import pytest

from app.workflow_engine.bindings.http_auth import get_access_token

_CLIENT_ID = "cid"
_CLIENT_SECRET = "cs-secret"
_TOKEN = "tok-abc123"


class _TokenHandler(BaseHTTPRequestHandler):
    """A minimal RFC 6749 §4.4 token endpoint: 200 + access_token for a valid
    client-credentials POST, 401 otherwise. Records the received form for the test."""

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        self.server.last_form = form

        valid = (
            form.get("grant_type") == "client_credentials"
            and form.get("client_id") == _CLIENT_ID
            and form.get("client_secret") == _CLIENT_SECRET
        )
        if valid:
            self._json(200, {"access_token": _TOKEN, "token_type": "Bearer", "expires_in": 3600})
        else:
            self._json(401, {"error": "invalid_client"})

    def _json(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass  # keep the test run quiet


@pytest.fixture
def token_server():
    """A real local token endpoint on an ephemeral port; yields (server, token_url)."""
    server = HTTPServer(("127.0.0.1", 0), _TokenHandler)
    server.last_form = None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}/token"
    server.shutdown()
    server.server_close()


def test_get_access_token_runs_client_credentials_grant(token_server):
    server, token_url = token_server
    token = get_access_token(token_url, _CLIENT_ID, _CLIENT_SECRET, scope="read:data")

    assert token == _TOKEN                    # the access_token was read out of the response
    assert server.last_form == {              # a spec-shaped client-credentials POST (creds in body)
        "grant_type": "client_credentials",
        "client_id": _CLIENT_ID,
        "client_secret": _CLIENT_SECRET,
        "scope": "read:data",
    }


def test_get_access_token_omits_scope_when_unset(token_server):
    server, token_url = token_server
    token = get_access_token(token_url, _CLIENT_ID, _CLIENT_SECRET)

    assert token == _TOKEN
    assert "scope" not in server.last_form    # no scope sent when the caller passes none
