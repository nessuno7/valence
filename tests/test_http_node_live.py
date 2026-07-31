"""End-to-end live tests for the HTTP connector node, built entirely through the API.

Both tests build the same connector pattern:

    user Trigger  ──HttpRequestInput──▶  v1_http_node  ──HttpRequestOutput──▶  user sink
    (emits the request)                  (issues it)                           (prints the response)

The trigger is a USER node whose output slot is the dev `HttpRequestInput` schema, so its
emitted request drops straight onto the HTTP node's input port with no shape drift. The
sink is a USER node whose input port is `HttpRequestOutput`; its code returns the response
content as the terminal payload.

  1. test_user_trigger_drives_http_node_to_unauthenticated_api
       Hits https://httpbingo.org/get (no key), `auth` binding left unfilled. Proves the
       unauthenticated path and that the request the trigger built is the one sent.

  2. test_http_node_injects_api_key_binding_against_openweathermap
       Hits OpenWeatherMap, which requires an `appid` API key. The key is stored via
       /resources/http-auth as an `api_key` (query) credential and attached to the HTTP
       node's `auth` binding — the trigger's request carries NO key, so a 200 proves the
       binding resolver injected it. Needs OWM_API_KEY in the environment / .env.

  3. test_http_node_spills_binary_png_to_store_and_downloads
       Hits https://httpbingo.org/image/png, a BINARY (image/png) response. The node
       can't inline bytes, so it spills them to the object store and returns a FileRef
       as `body`. A user Processor pulls that FileRef out of the HttpRequestOutput and
       hands it to the dev `v1_file_download_sink`, which persists it to a durable,
       downloadable key. The test then presigns + fetches the round-tripped object and
       asserts it is a complete PNG whose length matches the FileRef's size_bytes —
       proving the node captured the full binary body end to end (bytes handling).

PREREQUISITE: `HttpRequestInput`/`HttpRequestOutput` are @register_schema'd in
app/workflow_engine/dev/http_schemas.py so user contracts can name them.

Drives the real stack exactly like a client (POST /schemas → /contracts → /nodes →
/graphs → /runs, then poll /runs/{id}/status). Start it first (`make up`); the module
skips if the app (or a given target) isn't reachable. Created rows are left in the dev DB
(uuid-unique names so reruns never collide), matching tests/test_node_creation.py.
"""
import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from dotenv import load_dotenv

from tests.live import (
    BASE_URL,
    skip_if_offline,
    create_graph_payload as _create_graph_payload,
    start_run as _start_run,
    poll_for_status as _poll_for_status,
    poll_for_phase as _poll_for_phase,
    LOOP_POLL_TIMEOUT,
)

load_dotenv()  # nothing else loads .env for the test process → do it here so keys resolve

HTTPBINGO_URL = "https://httpbingo.org/get"
HTTPBINGO_PNG_URL = "https://httpbingo.org/image/png"
HTTPBINGO_BEARER_URL = "https://httpbingo.org/bearer"   # 401 without a Bearer, 200 (echoes it) with any
OWM_URL = "https://api.openweathermap.org/data/2.5/weather?q=London"
OWM_API_KEY = os.environ.get("OWM_API_KEY")

# A real OAuth2 client-credentials app's creds. The provider must accept the grant with
# the credentials in the POST BODY (client_secret_post) and NOT require an audience/
# resource param — that's all get_access_token sends. Duende's public demo works with no
# signup: OAUTH2_TOKEN_URL=https://demo.duendesoftware.com/connect/token,
# OAUTH2_CLIENT_ID=m2m, OAUTH2_CLIENT_SECRET=secret, OAUTH2_SCOPE=api.
OAUTH2_TOKEN_URL = os.environ.get("OAUTH2_TOKEN_URL")
OAUTH2_CLIENT_ID = os.environ.get("OAUTH2_CLIENT_ID")
OAUTH2_CLIENT_SECRET = os.environ.get("OAUTH2_CLIENT_SECRET")
OAUTH2_SCOPE = os.environ.get("OAUTH2_SCOPE")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"   # first 8 bytes of every PNG file


def _reachable(url: str) -> bool:
    try:
        httpx.get(url, timeout=10)
        return True
    except Exception:
        return False


skip_if_httpbingo_down = pytest.mark.skipif(
    not _reachable(HTTPBINGO_URL),
    reason=f"public test API {HTTPBINGO_URL} unreachable — skipping",
)
skip_if_no_owm_key = pytest.mark.skipif(
    not OWM_API_KEY,
    reason="OWM_API_KEY not set (env or .env) — add your OpenWeatherMap key to run this",
)
skip_if_png_down = pytest.mark.skipif(
    not _reachable(HTTPBINGO_PNG_URL),
    reason=f"public test API {HTTPBINGO_PNG_URL} unreachable — skipping",
)
skip_if_bearer_down = pytest.mark.skipif(
    not _reachable(HTTPBINGO_BEARER_URL),
    reason=f"public test API {HTTPBINGO_BEARER_URL} unreachable — skipping",
)
skip_if_no_oauth2_creds = pytest.mark.skipif(
    not (OAUTH2_TOKEN_URL and OAUTH2_CLIENT_ID and OAUTH2_CLIENT_SECRET),
    reason="OAUTH2_TOKEN_URL/CLIENT_ID/CLIENT_SECRET not set — add a client-credentials app's creds to run this",
)


def _name(prefix: str) -> str:
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _create(path: str, body: dict, expect: int = 201) -> dict:
    r = httpx.post(f"{BASE_URL}{path}", json=body, timeout=15)
    assert r.status_code == expect, f"POST {path} -> {r.status_code}: {r.text}"
    return r.json()


def _ensure(path: str, body: dict) -> str:
    """Idempotent create for a STABLY-NAMED shared building block (mirrors live.ensure,
    but this module drives the API with httpx directly, not the `c` fixture). 201 =
    created now (must be valid); 409 = a prior run already created this exact name, so
    the row is reused. Returns body['name']. Used so the fixed HTTP connector types live
    in the DB once, not once per run."""
    r = httpx.post(f"{BASE_URL}{path}", json=body, timeout=15)
    if r.status_code == 409:
        return body["name"]
    assert r.status_code == 201, f"POST {path} -> {r.status_code}: {r.text}"
    assert r.json()["valid"] is True, r.text
    return body["name"]


# One trigger contract and ONE response sink (contract + node) serve every test in the
# module — the sink's code and contract never vary, and the triggers differ only by the
# url baked into their code. All are stable-named, so they're created once and reused by
# every run; only the trigger NODE is distinct per target url (one stable node per url).
@pytest.fixture(scope="module")
def http_req_contract() -> str:
    """{} → HttpRequestInput trigger contract, shared by every request-emitting trigger."""
    return _ensure("/contracts/", {
        "name": "shared_HttpReqCnt", "input_ports": {},
        "output_slots": {"default": "HttpRequestInput"}, "config_schema": None,
    })


@pytest.fixture(scope="module")
def http_resp_sink() -> str:
    """User sink echoing the HttpRequestOutput's {status_code, ok, body} as terminals."""
    sink_cnt = _ensure("/contracts/", {
        "name": "shared_HttpRespCnt", "input_ports": {"default": "HttpRequestOutput"},
        "output_slots": {}, "config_schema": None,
    })
    # sink node: input port `default` unpacks to a named arg (the HttpRequestOutput dict).
    sink_code = (
        "def run(default, configs=None):\n"
        "    return {\n"
        "        'status_code': default['status_code'],\n"
        "        'ok': default['ok'],\n"
        "        'body': default['body'],\n"
        "    }\n"
    )
    return _ensure("/nodes/", {
        "name": "shared_HttpRespSink", "type": "Sink", "contract": sink_cnt, "code_submission": sink_code,
    })


def _req_trigger(url: str, contract: str) -> str:
    """A user Trigger that emits a GET `url` as an HttpRequestInput, on the shared trigger
    contract. One STABLE node per distinct url (keyed by a slug of the url), so the three
    targets share three rows total across all runs rather than one per run. The request
    carries NO auth — that's the HTTP node's binding's job, so the same shape serves both
    the unauthenticated and the API-key test. `auth` is a required HttpRequestInput field
    (no default), so it must be present even when None."""
    slug = re.sub(r"[^0-9a-zA-Z]+", "_", url)[:40]
    trig_code = (
        "def run(configs=None, **ports):\n"
        f"    return {{'default': {{'url': '{url}', 'method': 'GET', 'auth': None}}}}\n"
    )
    return _ensure("/nodes/", {
        "name": f"shared_HttpReqTrigger_{slug}", "type": "Trigger",
        "contract": contract, "code_submission": trig_code,
    })


def _connector_graph_id(trig_node: str, sink_node: str, http_bindings: dict | None = None) -> str:
    """Create the trigger → v1_http_node → sink graph and return its id. `http_bindings`
    fills the HTTP node's `auth` binding slot (None ⇒ unauthenticated)."""
    http: dict = {"id": "http", "type": "v1_http_node"}
    if http_bindings:
        http["bindings"] = http_bindings
    return _create_graph_payload({
        "name": _name("http_connector_graph"),
        "nodes": {
            "t":    {"id": "t", "type": trig_node},
            "http": http,
            "sink": {"id": "sink", "type": sink_node},
        },
        "edges": [
            {"from_node_id": "t",    "from_slot": "default", "to_node_id": "http", "to_port": "default"},
            {"from_node_id": "http", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    })


def _run_connector_graph(trig_node: str, sink_node: str, http_bindings: dict | None = None) -> dict:
    """Wire trigger → v1_http_node → sink, run it, and return the sink's terminal payload."""
    workflow_id = _start_run(_connector_graph_id(trig_node, sink_node, http_bindings))
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]
    result = (status.get("result") or {}).get("sink")
    assert result is not None, f"expected sink terminal output, got: {status.get('result')}"
    return result


@skip_if_offline
@skip_if_httpbingo_down
def test_user_trigger_drives_http_node_to_unauthenticated_api(http_req_contract, http_resp_sink):
    # sanity: the target really needs no login.
    assert httpx.get(HTTPBINGO_URL, timeout=10).status_code == 200

    trig_node = _req_trigger(HTTPBINGO_URL, http_req_contract)
    result = _run_connector_graph(trig_node, http_resp_sink)  # auth binding left unfilled

    assert result["status_code"] == 200, result
    assert result["ok"] is True, result
    # httpbingo echoes the request as JSON → the node parsed it to a dict, and the echoed
    # `url` proves the request the trigger built is the one that went out.
    assert result["body"]["url"] == HTTPBINGO_URL, result["body"]


@skip_if_offline
@skip_if_no_owm_key
def test_http_node_injects_api_key_binding_against_openweathermap(http_req_contract, http_resp_sink):
    # ── 0. sanity: the endpoint truly requires the key — keyless request is 401 ─
    keyless = httpx.get(OWM_URL, timeout=10)
    assert keyless.status_code == 401, (
        f"expected 401 without a key, got {keyless.status_code}: {keyless.text}"
    )

    # ── 1. store the key as an api_key(query, appid) http_auth credential ──────
    # (secret encrypted server-side; POST returns 200 with just id/name/type).
    auth = _create("/resources/http-auth", {
        "name": _name("owm_key"),
        "config": {"type": "api_key", "key": OWM_API_KEY, "name": "appid", "location": "query"},
    }, expect=200)
    auth_id = auth["id"]

    # ── 2. trigger emits the request WITHOUT the key — the binding injects appid ─
    trig_node = _req_trigger(OWM_URL, http_req_contract)
    result = _run_connector_graph(
        trig_node, http_resp_sink,
        http_bindings={"auth": {"kind": "http_auth", "alias": "auth", "id": auth_id}},
    )

    # ── 3. 200 + real weather content ⇒ the resolver attached the key at run time ─
    # (If this 401s, the OWM key is likely not activated yet — new keys can lag.)
    assert result["status_code"] == 200, result
    assert result["ok"] is True, result
    assert result["body"]["name"] == "London", result["body"]
    assert result["body"]["cod"] == 200, result["body"]


@skip_if_offline
@skip_if_bearer_down
@skip_if_no_oauth2_creds
def test_http_node_injects_oauth2_bearer_binding(http_req_contract, http_resp_sink):
    # ── 0. sanity: /bearer truly requires a token — no Authorization ⇒ 401 ──────
    keyless = httpx.get(HTTPBINGO_BEARER_URL, timeout=10)
    assert keyless.status_code == 401, (
        f"expected 401 without a token, got {keyless.status_code}: {keyless.text}"
    )

    # ── 1. store the client-credentials app as an oauth2 http_auth credential ───
    # (client_secret encrypted server-side; POST returns 200 with just id/name/type).
    config = {
        "type": "oauth2",
        "token_url": OAUTH2_TOKEN_URL,
        "client_id": OAUTH2_CLIENT_ID,
        "client_secret": OAUTH2_CLIENT_SECRET,
    }
    if OAUTH2_SCOPE:
        config["scope"] = OAUTH2_SCOPE
    auth = _create("/resources/http-auth", {"name": _name("oauth2_app"), "config": config}, expect=200)
    auth_id = auth["id"]

    # ── 2. trigger emits the request WITHOUT any token — the binding must run the
    #       client-credentials grant and attach the resulting Bearer ────────────
    trig_node = _req_trigger(HTTPBINGO_BEARER_URL, http_req_contract)
    result = _run_connector_graph(
        trig_node, http_resp_sink,
        http_bindings={"auth": {"kind": "http_auth", "alias": "auth", "id": auth_id}},
    )

    # ── 3. 200 + an echoed token ⇒ the resolver fetched a token at run time and set
    #       Authorization: Bearer. (A 401 here means the token exchange failed —
    #       likely the provider needs an audience/resource param or HTTP Basic creds.)
    assert result["status_code"] == 200, result
    assert result["ok"] is True, result
    assert result["body"]["authenticated"] is True, result["body"]
    assert result["body"]["token"], result["body"]   # httpbingo echoes the Bearer it received


# ── oauth2_authcode (user-login) binding, driven end to end through the HTTP node ─
# The client-credentials test above mints its own token at run time; the login flow
# can't — an access token only exists after a user completes the browser redirect. So
# these tests stand up a real (fake) OAuth token endpoint the app/worker CONTAINERS can
# reach (host.docker.internal), then drive the ACTUAL endpoints — POST create,
# GET /authorize, GET /callback (the app exchanges the code at our endpoint and stores
# the tokens) — and finally run the HTTP node, proving the resolver reads the stored
# tokens, attaches the Bearer, and refreshes when the access token has expired.


class _OAuthTokenHandler(BaseHTTPRequestHandler):
    """Fake OAuth2 token endpoint. Serves the authorization_code grant (the /callback
    exchange) and the refresh_token grant (the resolver's refresh), recording every
    grant it received so the test can assert which ran."""

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(n).decode()).items()}
        self.server.grants.append(form)
        if form.get("grant_type") == "authorization_code":
            payload = {"access_token": self.server.access_token,
                       "refresh_token": self.server.refresh_token,
                       "token_type": "Bearer", "expires_in": self.server.expires_in}
        elif form.get("grant_type") == "refresh_token":
            payload = {"access_token": self.server.refreshed_access_token,
                       "refresh_token": "rt-rotated", "token_type": "Bearer", "expires_in": 3600}
        else:
            payload = {"error": "unsupported_grant_type"}
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def oauth_token_server():
    """A fake token endpoint on the host, addressed as host.docker.internal so the app
    and worker CONTAINERS can reach it. `expires_in` defaults long (no refresh); a test
    can set `server.expires_in = 1` to force the resolver down the refresh path."""
    server = HTTPServer(("0.0.0.0", 0), _OAuthTokenHandler)
    tag = uuid.uuid4().hex[:8]
    server.grants = []
    server.access_token = f"at1-{tag}"           # issued by the code exchange
    server.refresh_token = f"rt1-{tag}"
    server.refreshed_access_token = f"at2-{tag}"  # issued by a refresh
    server.expires_in = 3600
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    yield server, f"http://host.docker.internal:{port}/token"
    server.shutdown()
    server.server_close()


def _create_login_binding(token_url: str, name_prefix: str = "oauth2_login") -> dict:
    return _create("/resources/http-auth", {"name": _name(name_prefix), "config": {
        "type": "oauth2_authcode",
        "authorization_url": "https://issuer.example/authorize",
        "token_url": token_url,
        "client_id": "cid",
        "client_secret": "cs-secret",
    }}, expect=200)


def _complete_login(auth_id: str, attempts: int = 3) -> bool:
    """Drive GET /authorize then GET /callback (simulating the provider redirect back).
    The app container exchanges the code at our token endpoint. Returns whether the row
    ended up 'connected' (False ⇒ the container couldn't reach the host endpoint).

    Retried because on Docker Desktop/WSL2 a freshly bound host port takes ~1-2s to
    become reachable via host.docker.internal — /authorize mints a fresh state each
    pass, so re-driving the whole flow is safe."""
    for i in range(attempts):
        if i:
            time.sleep(2)
        az = httpx.get(f"{BASE_URL}/resources/http-auth/{auth_id}/authorize", timeout=10)
        assert az.status_code == 200, az.text
        state = parse_qs(urlparse(az.json()["authorize_url"]).query)["state"][0]
        cb = httpx.get(f"{BASE_URL}/resources/http-auth/callback",
                       params={"code": "code-xyz", "state": state}, follow_redirects=False, timeout=15)
        assert cb.status_code in (302, 307), cb.text
        listed = {c["id"]: c for c in httpx.get(f"{BASE_URL}/resources/http-auth", timeout=10).json()}
        if listed[auth_id]["status"] == "connected":
            return True
    return False


@skip_if_offline
@skip_if_bearer_down
def test_http_node_attaches_oauth2_login_bearer_after_callback(oauth_token_server, http_req_contract, http_resp_sink):
    server, token_url = oauth_token_server

    # ── 0. sanity: /bearer truly requires a token — no Authorization ⇒ 401 ──────
    assert httpx.get(HTTPBINGO_BEARER_URL, timeout=10).status_code == 401

    # ── 1. create the login binding (no tokens yet) and run the real login flow:
    #       /authorize → /callback exchanges the code at our endpoint → tokens stored ─
    auth = _create_login_binding(token_url)
    assert auth["status"] == "needs_login", auth
    if not _complete_login(auth["id"]):
        pytest.skip("app container could not reach the host token endpoint — skipping full-flow e2e")
    assert any(g["grant_type"] == "authorization_code" for g in server.grants)

    # ── 2. trigger emits the request WITHOUT any token — the binding must attach the
    #       stored access token; httpbingo echoes exactly the Bearer it received ────
    trig_node = _req_trigger(HTTPBINGO_BEARER_URL, http_req_contract)
    result = _run_connector_graph(
        trig_node, http_resp_sink,
        http_bindings={"auth": {"kind": "http_auth", "alias": "auth", "id": auth["id"]}},
    )
    assert result["status_code"] == 200, result
    assert result["body"]["authenticated"] is True, result["body"]
    assert result["body"]["token"] == server.access_token, result["body"]


@skip_if_offline
@skip_if_bearer_down
def test_http_node_refreshes_expired_oauth2_login_token(oauth_token_server, http_req_contract, http_resp_sink):
    server, token_url = oauth_token_server
    server.expires_in = 1   # the code exchange issues an already-expired access token

    auth = _create_login_binding(token_url, "oauth2_login_refresh")
    if not _complete_login(auth["id"]):
        pytest.skip("app container could not reach the host token endpoint — skipping full-flow e2e")

    # the stored token is expired + a refresh token exists ⇒ the resolver must run the
    # refresh grant and attach the REFRESHED token, not the original.
    trig_node = _req_trigger(HTTPBINGO_BEARER_URL, http_req_contract)
    result = _run_connector_graph(
        trig_node, http_resp_sink,
        http_bindings={"auth": {"kind": "http_auth", "alias": "auth", "id": auth["id"]}},
    )
    assert result["status_code"] == 200, result
    assert result["body"]["token"] == server.refreshed_access_token, result["body"]
    assert any(g["grant_type"] == "refresh_token" for g in server.grants), server.grants


@skip_if_offline
@skip_if_bearer_down
def test_http_node_fails_oauth2_login_when_not_logged_in(http_req_contract, http_resp_sink):
    # A login binding whose user never completed the login (no access token, no refresh
    # token) must FAIL the run with the "log in again" message — not run unauthenticated.
    auth = _create_login_binding("https://issuer.example/token", "oauth2_login_unconnected")
    assert auth["status"] == "needs_login", auth

    trig_node = _req_trigger(HTTPBINGO_BEARER_URL, http_req_contract)
    graph_id = _connector_graph_id(
        trig_node, http_resp_sink,
        http_bindings={"auth": {"kind": "http_auth", "alias": "auth", "id": auth["id"]}},
    )
    workflow_id = _start_run(graph_id)
    status = _poll_for_phase(workflow_id, "failed", timeout=LOOP_POLL_TIMEOUT)
    assert "log in again" in status["message"], status


def _png_binary_pipeline(http_req_contract: str) -> tuple[str, str]:
    """Create a user Trigger that GETs the PNG url as an HttpRequestInput (on the shared
    trigger contract), and a user Processor that takes the HttpRequestOutput and re-emits
    its `body` (the FileRef the node spilled the binary to) on a FileRef output slot.
    Returns their type-names. The download sink is the dev `v1_file_download_sink`,
    added straight to the graph."""
    # processor contract: HttpRequestOutput in -> FileRef out (stable, reused each run).
    proc_cnt = _ensure("/contracts/", {
        "name": "shared_PngFileRefCnt", "input_ports": {"default": "HttpRequestOutput"},
        "output_slots": {"default": "FileRef"}, "config_schema": None,
    })

    trig_node = _req_trigger(HTTPBINGO_PNG_URL, http_req_contract)

    # processor: the FileRef the node spilled the binary body to lives at output.body.
    proc_code = (
        "def run(default, configs=None):\n"
        "    return {'default': default['body']}\n"
    )
    proc_node = _ensure("/nodes/", {
        "name": "shared_PngProcessor", "type": "Processor",
        "contract": proc_cnt, "code_submission": proc_code,
    })

    return trig_node, proc_node


@skip_if_offline
@skip_if_png_down
def test_http_node_spills_binary_png_to_store_and_downloads(http_req_contract):
    # Fetch the source once: sanity that the endpoint serves a real PNG binary, and a
    # ground truth to compare the node's byte-handling against (httpx auto-decodes any
    # transfer-encoding, so `content` is the raw PNG — exactly what the node stores).
    probe = httpx.get(HTTPBINGO_PNG_URL, timeout=10)
    assert probe.status_code == 200
    assert probe.headers["content-type"].split(";", 1)[0].strip() == "image/png"
    src = probe.content
    assert src[:8] == PNG_MAGIC and src[-8:] == b"IEND\xaeB\x60\x82", "source is not a complete PNG"

    trig_node, proc_node = _png_binary_pipeline(http_req_contract)

    graph = {
        "name": _name("http_png_download_graph"),
        "nodes": {
            "t":    {"id": "t", "type": trig_node},
            "http": {"id": "http", "type": "v1_http_node"},
            "proc": {"id": "proc", "type": proc_node},
            "sink": {"id": "sink", "type": "v1_file_download_sink"},
        },
        "edges": [
            {"from_node_id": "t",    "from_slot": "default", "to_node_id": "http", "to_port": "default"},
            {"from_node_id": "http", "from_slot": "default", "to_node_id": "proc", "to_port": "default"},
            {"from_node_id": "proc", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    graph_id = _create_graph_payload(graph)
    workflow_id = _start_run(graph_id)
    status = _poll_for_status(workflow_id, "COMPLETED", timeout=LOOP_POLL_TIMEOUT)
    assert "COMPLETED" in status["message"]

    # ── the download sink records the saved file as a FileRef in the run result ──
    saved = (status.get("result") or {}).get("sink", {}).get("file")
    assert saved is not None, f"no saved FileRef in sink result: {status.get('result')}"
    assert saved["content_type"] == "image/png", saved
    # Core bytes-handling proof, independent of object-store reachability: the node
    # read the WHOLE binary body (not a Content-Length guess, not a truncated stream)
    # and carried its true length all the way to the saved file.
    assert saved["size_bytes"] == len(src), (saved["size_bytes"], len(src))

    # ── the sink exposes a downloadable, presigned URL for that FileRef ──────────
    r = httpx.get(f"{BASE_URL}/runs/{workflow_id}/download/sink", timeout=15)
    assert r.status_code == 200, f"download endpoint {r.status_code}: {r.text}"
    url = r.json()["url"]

    # Full round-trip byte-identity check. The presigned URL is signed for the
    # browser-facing endpoint (S3_PUBLIC_ENDPOINT_URL, e.g. localhost:9000), which is
    # only routable when the tests run on the host — not from inside the app container
    # (where MinIO is minio:9000). Skip just this leg when that host is unreachable;
    # the size assertion above already proves the node handled every byte.
    try:
        blob = httpx.get(url, timeout=30).content
    except httpx.ConnectError:
        pytest.skip("presigned store endpoint not routable from here (running in-container) "
                    "— size check above already covers byte handling")
    assert blob == src, "round-tripped PNG differs from the source the node fetched"
