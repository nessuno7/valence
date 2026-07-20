"""User-node cache invalidation — the THREE-way version gate on materialize.user_nodes.

The node cache rebuilds only when its version key changes, and that key is a triple:
(node_version, contract_version, schema_version). The schema arm is load-bearing and
subtle: a schema edit rebuilds the schema pydantic models as NEW objects, so any node
class cached against the old ones is stale — and edge validation is identity-based, so a
stale node's ports would wrongly fail to match. `test_user_contracts_cache_invalidation`
(in test_contracts_api) pins the analogous CONTRACT cache; this pins the NODE cache,
whose schema arm was untested.

Two layers:
  1. Unit (monkeypatch, no HTTP): drive each of the three version arms independently and
     assert user_nodes rebuilds exactly when one changes — mirroring the contract test.
  2. Live (HTTP): broken-then-fixed — a node on a contract that references a not-yet-created
     schema is dropped from the cache (its type won't even resolve in a graph); creating the
     missing schema bumps schema_version, the node rebuilds, and the SAME graph now validates
     and runs — all without touching the node row.
"""
import uuid

import httpx
import pytest

import app.workflow_engine.nodes.materialize as mat
from tests import live


# ── 1. unit: the three-way version gate ───────────────────────────────────────
class _DummyDB:
    pass


def test_user_nodes_cache_invalidation(monkeypatch):
    """user_nodes() rebuilds iff its (node, contract, schema) version key changes.
    A stub build_nodes lets us count rebuilds without a real DB/contract."""
    ver = {"n": (1, "a"), "c": (1, "a"), "s": (1, "a")}   # controllable version arms
    builds: list[str] = []
    db = _DummyDB()   # threaded through, never touched (repo fns are stubbed)

    monkeypatch.setattr(mat, "get_node_dict", lambda db, user_id: {})
    monkeypatch.setattr(mat, "user_contracts", lambda db, user_id: {})   # build_nodes' only DB reach
    monkeypatch.setattr(mat, "node_version", lambda db, user_id: ver["n"])
    monkeypatch.setattr(mat, "contract_version", lambda db, user_id: ver["c"])
    monkeypatch.setattr(mat, "schema_version", lambda db, user_id: ver["s"])

    real_build = mat.build_nodes

    def spy_build(db, d, user_id):
        builds.append(user_id)
        return real_build(db, d, user_id)   # real: sets _user_node_cache[uid] so cache-hit works

    monkeypatch.setattr(mat, "build_nodes", spy_build)

    uid = "node_cache_test_user"
    mat._user_node_cache.pop(uid, None)
    mat._node_cache_version.pop(uid, None)

    first = mat.user_nodes(db, uid)
    assert builds == [uid]                       # built once

    second = mat.user_nodes(db, uid)             # unchanged version -> cache hit, same object
    assert builds == [uid]
    assert second is first

    ver["n"] = (2, "b")                          # node collection changed -> rebuild
    mat.user_nodes(db, uid)
    assert builds == [uid, uid]

    ver["c"] = (2, "b")                          # contract collection changed -> rebuild
    mat.user_nodes(db, uid)
    assert builds == [uid, uid, uid]

    ver["s"] = (2, "b")                          # SCHEMA collection changed -> rebuild (the gap)
    mat.user_nodes(db, uid)
    assert builds == [uid, uid, uid, uid]


# ── 2. live: broken-then-fixed recovery through the node cache ─────────────────
_live_stack = live.skip_if_offline


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _u(prefix: str) -> str:
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


TRIGGER_CODE = "def run(configs):\n    return {'default': {'value': 7}}\n"
SINK_CODE = "def run(default, configs):\n    return {'got': default['value']}\n"


@_live_stack
def test_node_on_broken_contract_recovers_when_schema_created(c):
    # A user schema the contracts reference — created LATER, so contracts start broken.
    box = _u("LateBox")

    # Contracts referencing the missing schema: saved (201) but invalid (unknown schema).
    trg_c, sink_c = _u("LateTrgC"), _u("LateSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": box}, "config_schema": None})["valid"] is False
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": box},
                                    "output_slots": {}, "config_schema": None})["valid"] is False

    # Nodes on those broken contracts: saved invalid. Because the contract doesn't build,
    # build_nodes drops them from the cache entirely — so their TYPE won't resolve in a graph.
    trg_n, sink_n = _u("late_trigger"), _u("late_sink")
    assert _post(c, "/nodes/", {"name": trg_n, "type": "Trigger", "contract": trg_c,
                                "code_submission": TRIGGER_CODE})["valid"] is False
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink", "contract": sink_c,
                                "code_submission": SINK_CODE})["valid"] is False

    graph = {
        "name": _u("late_pipeline"),
        "nodes": {"trg": {"id": "trg", "type": trg_n}, "s": {"id": "s", "type": sink_n}},
        "edges": [{"from_node_id": "trg", "from_slot": "default", "to_node_id": "s", "to_port": "default"}],
    }
    # Dropped from cache -> the node type is unknown -> graph create is rejected (422).
    assert c.post("/graphs/", json=graph).status_code == 422

    # Fix the dependency: create the schema. This bumps schema_version, so the next node
    # build rebuilds the cache and both nodes become valid — with NO edit to the node rows.
    assert _post(c, "/schemas/", {"name": box, "fields": {"value": "int"}})["valid"] is True

    created = _post(c, "/graphs/", graph)               # same graph, now accepted
    assert created["valid"] is True, created["validation_errors"]

    workflow_id = live.start_run(created["id"])
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    assert (status.get("result") or {}).get("s", {}).get("got") == 7, status
