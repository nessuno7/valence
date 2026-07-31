"""End-to-end DEV user-node HTTP pipelines, driven ONLY through the HTTP API.

Sibling to tests/test_dev_db_node_pipeline.py. That test proves a `dev=True` user node
can reach a DB *through self*; this one proves a dev node can issue API requests that the
built-in `v1_http_node` fundamentally CANNOT express. A dev node (dev=True) runs its
code_submission in-process on the worker (no docker sandbox), so its own run() can
`import httpx` and drive the network directly — then `return` the slot payload the base
emits.

The v1 HTTP node (app/workflow_engine/dev/http_schemas.py, HttpRequestInput) does exactly
ONE request with static method/url/headers/body and one of four fixed auth schemes
(bearer/basic/api_key/digest). Each test below needs something outside that envelope:

  1. cursor/pagination — aggregate an a-priori-unknown number of sequential requests into
     one output (no loops in a static v1 DAG; page count only known from the responses).
  2. multi-step dependent — the 2nd request's body is computed from the 1st's response,
     inside a single node (v1 issues one static request).
  3. per-request HMAC — sign the outgoing request with HMAC-SHA256 over its body; v1's
     four auth schemes can't compute a signature.

Every dev node is a Trigger (no inputs) that emits an IntBox {value}; all three feed the
shared `count_sink` ({count: value}), so the pipeline is identical to the DB test's shape:

    dev Trigger (dev=True, httpx in run())  ──IntBox──▶  count_sink → {count: value}

The asserted `count` (5 / 36 / 1) can only arise if the multi-request / signed operation
actually ran. All targets hit httpbingo.org (keyless, deterministic, echoes the request
back), the same public API tests/test_http_node_live.py uses. Requires the full stack up
(`make up`); skips if the app or httpbingo is unreachable.
"""
import httpx
import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

HTTPBINGO = "https://httpbingo.org"


def _reachable(url: str) -> bool:
    try:
        httpx.get(url, timeout=10)
        return True
    except Exception:
        return False


skip_if_httpbingo_down = pytest.mark.skipif(
    not _reachable(f"{HTTPBINGO}/get"),
    reason=f"public test API {HTTPBINGO} unreachable — skipping",
)


# ── dev-node code submissions (run in-process on the worker, dev=True) ─────────

# 1. Pagination: read `total` from the FIRST echoed response, then follow pages 2..total,
#    aggregating the count of requests made into one output. httpbingo's /anything echoes
#    the query back under `args` (go-httpbin returns each value as a list).
PAGINATE_CODE = (
    "def run(configs):\n"
    "    import httpx\n"
    "    base = 'https://httpbingo.org/anything'\n"
    "    def _one(v):\n"
    "        return v[0] if isinstance(v, list) else v\n"
    "    first = httpx.get(base, params={'page': 1, 'total': 5}, timeout=30).json()\n"
    "    total = int(_one(first['args']['total']))\n"
    "    pages = 1\n"
    "    while pages < total:\n"
    "        pages += 1\n"
    "        r = httpx.get(base, params={'page': pages, 'total': total}, timeout=30)\n"
    "        r.raise_for_status()\n"
    "    return {'default': {'value': pages}}\n"
)

# 2. Multi-step dependent: fetch a token from /uuid, POST it to /anything, and confirm the
#    server echoed back the SAME token — emit its length (36) only if the round-trip held.
CHAIN_CODE = (
    "def run(configs):\n"
    "    import httpx\n"
    "    token = httpx.get('https://httpbingo.org/uuid', timeout=30).json()['uuid']\n"
    "    echoed = httpx.post('https://httpbingo.org/anything',\n"
    "                        json={'token': token}, timeout=30).json()\n"
    "    got = echoed['json']['token']\n"
    "    return {'default': {'value': len(got) if got == token else 0}}\n"
)

# 3. Per-request HMAC: sign f'{ts}.{body}' with HMAC-SHA256, send the signature as a header,
#    then recompute from the echoed timestamp+body and emit 1 iff the echoed signature
#    matches — proving a validly-signed request actually went out.
SIGN_CODE = (
    "def run(configs):\n"
    "    import hmac, hashlib, json, time, httpx\n"
    "    secret = b'dev-shared-secret'\n"
    "    ts = str(int(time.time()))\n"
    "    body = json.dumps({'amount': 100}, separators=(',', ':'))\n"
    "    sig = hmac.new(secret, f'{ts}.{body}'.encode(), hashlib.sha256).hexdigest()\n"
    "    echoed = httpx.post('https://httpbingo.org/anything', content=body,\n"
    "                        headers={'X-Timestamp': ts, 'X-Signature': sig,\n"
    "                                 'Content-Type': 'application/json'}, timeout=30).json()\n"
    "    def _one(v):\n"
    "        return v[0] if isinstance(v, list) else v\n"
    "    hdr = echoed['headers']\n"
    "    recomputed = hmac.new(secret, f\"{_one(hdr['X-Timestamp'])}.{echoed['data']}\".encode(),\n"
    "                          hashlib.sha256).hexdigest()\n"
    "    return {'default': {'value': int(_one(hdr['X-Signature']) == recomputed)}}\n"
)


def _run_dev_http(c, name: str, contract: str, sink: str, code: str) -> dict:
    """Create a stable-named dev Trigger running `code`, wire it dev → count_sink, run it,
    and return the settled run's result payload."""
    trig = live.ensure(c, "/nodes/", {"name": name, "type": "Trigger", "contract": contract,
                                      "dev": True, "code_submission": code})
    graph = {
        "name": _u("dev_http_pipeline"),
        "nodes": {
            "src":  {"id": "src", "type": trig},
            "sink": {"id": "sink", "type": sink},
        },
        "edges": [
            {"from_node_id": "src", "from_slot": "default", "to_node_id": "sink", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    return status.get("result") or {}


@skip_if_httpbingo_down
def test_dev_http_pagination_aggregates_pages(c, intbox_trigger_contract, count_sink):
    # The dev node follows the server-echoed `total` cursor across 5 sequential requests
    # and aggregates the page count — un-expressible as a single v1 HTTP node.
    result = _run_dev_http(c, "shared_dev_http_paginate", intbox_trigger_contract, count_sink,
                           PAGINATE_CODE)
    assert result.get("sink", {}).get("count") == 5, result


@skip_if_httpbingo_down
def test_dev_http_dependent_request_chains_token(c, intbox_trigger_contract, count_sink):
    # The 2nd request carries a value fetched from the 1st response; a uuid is 36 chars,
    # so count == 36 only if the token round-tripped through the dependent request.
    result = _run_dev_http(c, "shared_dev_http_chain", intbox_trigger_contract, count_sink,
                           CHAIN_CODE)
    assert result.get("sink", {}).get("count") == 36, result


@skip_if_httpbingo_down
def test_dev_http_hmac_signed_request(c, intbox_trigger_contract, count_sink):
    # The node signs the request body with HMAC-SHA256 (no v1 auth scheme can); count == 1
    # only if the echoed signature recomputes from the echoed timestamp+body.
    result = _run_dev_http(c, "shared_dev_http_hmac", intbox_trigger_contract, count_sink,
                           SIGN_CODE)
    assert result.get("sink", {}).get("count") == 1, result
