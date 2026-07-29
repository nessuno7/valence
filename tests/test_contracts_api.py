"""Live-HTTP tests for the node-contract CRUD API (app/api/routers/contracts.py).

These hit an ACTUAL running server (not TestClient) and mutate the real dev DB
under MOCK_USER_ID. ALL created contracts/schemas are LEFT in the DB (valid and
invalid, uuid-unique names so reruns don't collide) so they're visible in the
frontend — the broken ones flagged red. Start the app first (e.g. `uvicorn
app.main:app`); if it isn't reachable the whole module skips. Override the target
with SCHEMA_API_URL (default http://localhost:8000) — same server as the schema
tests.

The /contracts router validates port/slot/config schema names against the valid
schema namespace read from the request db (dev schemas + the user's schemas that
build cleanly), so a contract can reference a real user schema — see the
user-schema tests below.

Assertions are scoped to the rows each test creates (matched by id/name), because
the shared dev DB may already hold other contracts and schemas.
"""
import os
import uuid

import httpx
import pytest

import app.workflow_engine.dev.nodes  # noqa: F401 — registers dev schemas + dev contracts

BASE_URL = os.environ.get("SCHEMA_API_URL", "http://localhost:8000")


@pytest.fixture(scope="module")
def live():
    c = httpx.Client(base_url=BASE_URL, timeout=10.0, follow_redirects=True)
    try:
        c.get("/contracts/")
    except httpx.ConnectError:
        c.close()
        pytest.skip(f"app not running at {BASE_URL} — start it, then rerun")
    yield c
    c.close()


@pytest.fixture
def track(live):
    """Collects created (id, name) pairs but deletes NOTHING — every created
    contract/schema (valid AND invalid) is left in the dev DB so it shows up in
    the frontend, with the broken ones flagged red. Safe because schema
    validate_single_schema is now scoped to a schema's own dependency subtree, so
    a lingering broken schema no longer flags unrelated creates. Names are uuid-
    unique so reruns never collide; `make venv-test` resets the DB before each run."""
    ids = {"contracts": [], "schemas": []}
    yield ids


def _name(prefix: str = "c") -> str:
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _good(name: str) -> dict:
    # A valid contract: every port/slot/config names a real dev schema.
    return {
        "name": name,
        "input_ports": {"default": "IntBox"},
        "output_slots": {"default": "IntBox"},
        "config_schema": "IntBox",
    }


def _create_contract(live, track, body: dict) -> httpx.Response:
    r = live.post("/contracts/", json=body)
    if r.status_code == 201:
        track["contracts"].append((r.json()["id"], body["name"]))
    return r


def _create_schema(live, track, name: str, fields: dict) -> httpx.Response:
    r = live.post("/schemas/", json={"name": name, "fields": fields})
    if r.status_code == 201:
        track["schemas"].append((r.json()["id"], name))
    return r


# ── create ───────────────────────────────────────────────────────────

def test_create_contract_valid(live, track):
    r = _create_contract(live, track, _good(_name()))
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["valid"] is True
    assert b["validation_errors"] == []


def test_create_no_config_valid(live, track):
    # config_schema=None (contract takes no config) + empty output_slots is valid.
    r = _create_contract(live, track, {
        "name": _name("sink"), "input_ports": {"default": "IntBox"}, "output_slots": {}, "config_schema": None,
    })
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["valid"] is True
    assert b["validation_errors"] == []
    assert live.get(f"/contracts/{b['id']}").json()["config_schema"] is None


def test_create_reserved_port_name_saved_invalid(live, track):
    # Input ports become run() kwargs alongside self/configs/run_count, so those
    # names are reserved: still saved (201) but flagged invalid with a message.
    for reserved in ("self", "configs", "run_count"):
        r = _create_contract(live, track, {
            "name": _name("resv"), "input_ports": {reserved: "IntBox"},
            "output_slots": {"default": "IntBox"}, "config_schema": None,
        })
        assert r.status_code == 201
        b = r.json()
        assert b["valid"] is False, reserved
        assert any("reserved" in e for e in b["validation_errors"]), b["validation_errors"]


def test_reserved_names_allowed_as_output_slots(live, track):
    # Slots never become kwargs — the reservation applies to input ports only.
    r = _create_contract(live, track, {
        "name": _name("slotok"), "input_ports": {"default": "IntBox"},
        "output_slots": {"configs": "IntBox"}, "config_schema": None,
    })
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is True
    assert b["validation_errors"] == []


def test_create_unknown_schema_saved_invalid(live, track):
    # Unknown port schema: still saved (201) but flagged invalid with a message.
    r = _create_contract(live, track, {
        "name": _name("bad"), "input_ports": {"in": "Nope"}, "output_slots": {}, "config_schema": "IntBox",
    })
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any("Nope" in e for e in b["validation_errors"]), b["validation_errors"]


def test_create_duplicate_name_409(live, track):
    name = _name()
    assert _create_contract(live, track, _good(name)).status_code == 201
    assert _create_contract(live, track, _good(name)).status_code == 409


# ── contracts against real user schemas in the DB ────────────────────

def test_contract_referencing_saved_user_schema_valid(live, track):
    # A user schema saved valid in the DB is a usable port type.
    sname = _name("OrderLine")
    assert _create_schema(live, track, sname, {"qty": "int"}).json()["valid"] is True
    r = _create_contract(live, track, {
        "name": _name("uses_user"), "input_ports": {"default": sname}, "output_slots": {}, "config_schema": None,
    })
    assert r.status_code == 201
    assert r.json()["valid"] is True


def test_contract_referencing_broken_user_schema_invalid(live, track):
    # A schema saved but broken (unknown container) doesn't build, so a contract
    # pointing at it is flagged invalid.
    sname = _name("Broken")
    assert _create_schema(live, track, sname, {"x": {"container": "set", "arg": "int"}}).json()["valid"] is False
    r = _create_contract(live, track, {
        "name": _name("uses_broken"), "input_ports": {"default": sname}, "output_slots": {}, "config_schema": None,
    })
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any(sname in e for e in b["validation_errors"]), b["validation_errors"]


# ── list / get ───────────────────────────────────────────────────────

def test_list_contracts(live, track):
    name = _name()
    cid = _create_contract(live, track, _good(name)).json()["id"]
    r = live.get("/contracts/")
    assert r.status_code == 200
    row = next((c for c in r.json() if c["id"] == cid), None)
    assert row is not None
    assert row["name"] == name


def test_get_contract_returns_full_body(live, track):
    cid = _create_contract(live, track, _good(_name())).json()["id"]
    r = live.get(f"/contracts/{cid}")
    assert r.status_code == 200
    b = r.json()
    assert b["input_ports"] == {"default": "IntBox"}
    assert b["output_slots"] == {"default": "IntBox"}
    assert b["config_schema"] == "IntBox"
    assert b["valid"] is True


def test_get_missing_404(live):
    assert live.get(f"/contracts/{uuid.uuid4().hex}").status_code == 404


# ── update ───────────────────────────────────────────────────────────

def test_update_contract_persists(live, track):
    name = _name()
    cid = _create_contract(live, track, _good(name)).json()["id"]
    r = live.put(f"/contracts/{cid}", json={**_good(name), "output_slots": {"default": "TriggerOutput"}})
    assert r.status_code == 200
    assert r.json()["valid"] is True
    # change is persisted
    assert live.get(f"/contracts/{cid}").json()["output_slots"] == {"default": "TriggerOutput"}


def test_update_rename_409(live, track):
    name = _name()
    cid = _create_contract(live, track, _good(name)).json()["id"]
    r = live.put(f"/contracts/{cid}", json={**_good(name), "name": _name("renamed")})
    assert r.status_code == 409


def test_update_missing_404(live):
    assert live.put(f"/contracts/{uuid.uuid4().hex}", json=_good(_name())).status_code == 404


# ── validate ─────────────────────────────────────────────────────────

def test_validate_reports_invalid_by_name(live, track):
    good_name, bad_name = _name("good"), _name("bad")
    _create_contract(live, track, _good(good_name))
    _create_contract(live, track, {
        "name": bad_name, "input_ports": {"in": "Nope"}, "output_slots": {}, "config_schema": "IntBox",
    })
    r = live.get("/contracts/validate")
    assert r.status_code == 200
    b = r.json()
    assert b["valid"] is False                     # at least our bad contract is invalid
    assert good_name not in b["invalid"]
    assert bad_name in b["invalid"]
    assert any("Nope" in e for e in b["invalid"][bad_name])


def test_validate_valid_contract_not_reported(live, track):
    # A freshly created valid contract must not appear in the invalid map.
    # (The dev DB is shared, so global b["valid"] can't be asserted.)
    name = _name("good")
    _create_contract(live, track, _good(name))
    b = live.get("/contracts/validate").json()
    assert name not in b["invalid"]


# ── delete ───────────────────────────────────────────────────────────

def test_delete_contract(live, track):
    cid = _create_contract(live, track, _good(_name())).json()["id"]
    assert live.delete(f"/contracts/{cid}").status_code == 204
    assert live.get(f"/contracts/{cid}").status_code == 404


def test_delete_missing_404(live):
    assert live.delete(f"/contracts/{uuid.uuid4().hex}").status_code == 404


def test_delete_schema_strands_contract(live, track):
    # A contract (node) whose port references a user schema goes invalid when that
    # schema is deleted — the same cross-store scenario the frontend handles by
    # re-validating contracts after a schema delete. The now-broken contract is
    # LEFT in the DB as a persistent broken contract.
    sname = _name("cs")
    sid = _create_schema(live, track, sname, {"n": "int"}).json()["id"]
    cname = _name("uses_deleted")
    c = _create_contract(live, track, {
        "name": cname, "input_ports": {"default": sname}, "output_slots": {}, "config_schema": None,
    })
    assert c.json()["valid"] is True                 # valid while the schema exists
    cid = c.json()["id"]

    assert live.delete(f"/schemas/{sid}").status_code == 204

    assert cname in live.get("/contracts/validate").json()["invalid"]
    got = live.get(f"/contracts/{cid}").json()
    assert got["valid"] is False
    assert any(sname in e for e in got["validation_errors"])


# ── user_contracts cache invalidation (unit — no HTTP / no dev DB) ────

class _DummyDB:
    pass


def test_user_contracts_cache_invalidation(monkeypatch):
    """user_contracts() rebuilds only when its version key changes, and the key
    covers BOTH the contract collection and the schema collection — a schema edit
    must invalidate cached contracts (identity-based edge validation)."""
    import app.workflow_engine.contracts.materialize as mat

    defs = {"ct": {"input_ports": {"default": "IntBox"}, "output_slots": {}, "config_schema": ""}}
    ver = {"c": (1, "a"), "s": (1, "a")}   # controllable (contract_version, schema_version)
    builds: list[str] = []
    db = _DummyDB()   # threaded through, never touched (repo fns are stubbed)

    monkeypatch.setattr(mat, "get_contract_dict", lambda db, user_id: defs)
    monkeypatch.setattr(mat, "user_models", lambda db, user_id: {})       # dev schemas only
    monkeypatch.setattr(mat, "contract_version", lambda db, user_id: ver["c"])
    monkeypatch.setattr(mat, "schema_version", lambda db, user_id: ver["s"])

    real_build = mat.build_contracts

    def spy_build(db, d, user_id):
        builds.append(user_id)
        return real_build(db, d, user_id)

    monkeypatch.setattr(mat, "build_contracts", spy_build)

    uid = "cache_test_user"
    mat._user_contract_cache.pop(uid, None)
    mat._contract_cache_version.pop(uid, None)

    first = mat.user_contracts(db, uid)
    assert builds == [uid]            # built once
    assert "ct" in first

    # unchanged version -> cache hit, no rebuild, same dict object
    second = mat.user_contracts(db, uid)
    assert builds == [uid]
    assert second is first

    # contract collection changed -> rebuild
    ver["c"] = (2, "b")
    third = mat.user_contracts(db, uid)
    assert builds == [uid, uid]
    assert third is not first

    # schema collection changed -> rebuild (the dual-version guarantee)
    ver["s"] = (2, "b")
    mat.user_contracts(db, uid)
    assert builds == [uid, uid, uid]
