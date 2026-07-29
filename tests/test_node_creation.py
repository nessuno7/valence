"""Live-HTTP tests for the user-node CRUD API (app/api/routers/user_nodes.py).

These hit an ACTUAL running server (not TestClient) and mutate the real dev DB
under MOCK_USER_ID, exercising the full user-defined stack the frozen-spec run
machinery depends on: schema -> contract -> node. Every created row (valid AND
invalid, uuid-unique names so reruns never collide) is LEFT in the DB so it shows
up in the frontend, broken ones flagged red. Start the app first (`make up`); if it
isn't reachable the whole module skips. Override the target with SCHEMA_API_URL.

All error assertions read from the HTTP response — hard errors as 4xx status codes
(409 duplicate name, 404 missing), soft/structural errors as valid=false plus the
`validation_errors` list in the 201 body (a node is always saved once its name is
unique, then flagged). User nodes are validated, not executed here: base types carry
no concrete `execute` yet (that arrives with user-authored code), so a run using one
would park — out of scope for creation coverage.
"""
import os
import uuid

import httpx
import pytest

BASE_URL = os.environ.get("SCHEMA_API_URL", "http://localhost:8000")


@pytest.fixture(scope="module")
def live():
    c = httpx.Client(base_url=BASE_URL, timeout=10.0, follow_redirects=True)
    try:
        c.get("/nodes/base-types")
    except httpx.ConnectError:
        c.close()
        pytest.skip(f"app not running at {BASE_URL} — start it, then rerun")
    yield c
    c.close()


@pytest.fixture
def track(live):
    """Collects created (id, name) triples per collection but deletes NOTHING —
    every created node/contract/schema is left in the dev DB (broken ones flagged
    red in the frontend). Names are uuid-unique so reruns never collide;
    `make venv-test` resets the DB before each run."""
    ids = {"nodes": [], "contracts": [], "schemas": []}
    yield ids


def _name(prefix: str = "n") -> str:
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


# ── builders ─────────────────────────────────────────────────────────
def _good_contract(name: str) -> dict:
    # every port/slot/config names the IntBox dev schema → a valid contract
    return {
        "name": name,
        "input_ports": {"default": "IntBox"},
        "output_slots": {"default": "IntBox"},
        "config_schema": "IntBox",
    }


def _sink_contract(name: str) -> dict:
    # no output slots — what a sink node's check_structure requires
    return {"name": name, "input_ports": {"default": "IntBox"}, "output_slots": {}, "config_schema": None}


# ── create helpers (track what they make) ────────────────────────────
def _create_schema(live, track, name: str, fields: dict) -> httpx.Response:
    r = live.post("/schemas/", json={"name": name, "fields": fields})
    if r.status_code == 201:
        track["schemas"].append((r.json()["id"], name))
    return r


def _create_contract(live, track, body: dict) -> httpx.Response:
    r = live.post("/contracts/", json=body)
    if r.status_code == 201:
        track["contracts"].append((r.json()["id"], body["name"]))
    return r


def _create_node(live, track, body: dict) -> httpx.Response:
    # Every code-driven base type (all but LLM) needs a snippet to be flagged valid.
    # The runner calls solution.run(**inputs, configs=configs): ports unpack to named
    # params, no bindings. (Validated, not executed here, so the body is a no-op.)
    body.setdefault("code_submission", "def run(configs=None, **ports):\n    return {}")
    r = live.post("/nodes/", json=body)
    if r.status_code == 201:
        track["nodes"].append((r.json()["id"], body["name"]))
    return r


def _node_on_new_contract(live, track, type_: str = "Processor") -> httpx.Response:
    # convenience: mint a fresh valid contract, then a node of `type_` bound to it
    cname = _name("cnt")
    assert _create_contract(live, track, _good_contract(cname)).json()["valid"] is True
    return _create_node(live, track, {"name": _name(), "type": type_, "contract": cname})


# ── create ───────────────────────────────────────────────────────────
def test_create_processor_node_valid(live, track):
    r = _node_on_new_contract(live, track, "Processor")
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["valid"] is True
    assert b["validation_errors"] == []


def test_create_sink_node_valid(live, track):
    # a sink node needs a contract with NO output slots
    cname = _name("sinkcnt")
    assert _create_contract(live, track, _sink_contract(cname)).json()["valid"] is True
    r = _create_node(live, track, {"name": _name("sink"), "type": "Sink", "contract": cname})
    assert r.status_code == 201, r.text
    b = r.json()
    assert b["valid"] is True, b["validation_errors"]
    assert b["validation_errors"] == []


def test_create_full_user_stack_valid(live, track):
    # the crux: a user SCHEMA -> user CONTRACT on it -> user NODE on that contract,
    # every layer built from the user's own definitions, all flagged valid.
    sname = _name("Money")
    assert _create_schema(live, track, sname, {"amount": "int", "currency": "str"}).json()["valid"] is True
    cname = _name("MoneyIO")
    contract = {"name": cname, "input_ports": {"default": sname},
                "output_slots": {"default": sname}, "config_schema": sname}
    assert _create_contract(live, track, contract).json()["valid"] is True
    r = _create_node(live, track, {"name": _name("MoneyProc"), "type": "Processor", "contract": cname})
    assert r.status_code == 201, r.text
    assert r.json()["valid"] is True, r.json()["validation_errors"]


def test_create_unknown_type_saved_invalid(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    r = _create_node(live, track, {"name": _name("badtype"), "type": "NotARealBase", "contract": cname})
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any("NotARealBase" in e and "not a valid node type" in e for e in b["validation_errors"]), b["validation_errors"]


def test_create_missing_contract_saved_invalid(live, track):
    r = _create_node(live, track, {"name": _name("nocnt"), "type": "Processor", "contract": "DoesNotExist"})
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any("DoesNotExist" in e and "does not exist" in e for e in b["validation_errors"]), b["validation_errors"]


def test_create_node_on_broken_contract_invalid(live, track):
    # contract references an unknown schema → it doesn't build → a node bound to it
    # is flagged "contract ... is invalid" (not "does not exist").
    cname = _name("brokencnt")
    bad = {"name": cname, "input_ports": {"in": "Nope"}, "output_slots": {}, "config_schema": None}
    assert _create_contract(live, track, bad).json()["valid"] is False
    r = _create_node(live, track, {"name": _name("usesbroken"), "type": "Processor", "contract": cname})
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any(cname in e and "invalid" in e for e in b["validation_errors"]), b["validation_errors"]


def test_create_sink_with_output_slots_invalid(live, track):
    # sink.check_structure rejects a contract that declares output slots.
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))   # has output_slots
    r = _create_node(live, track, {"name": _name("badsink"), "type": "Sink", "contract": cname})
    assert r.status_code == 201
    b = r.json()
    assert b["valid"] is False
    assert any("output slot" in e.lower() for e in b["validation_errors"]), b["validation_errors"]


def test_create_duplicate_name_409(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    name = _name()
    assert _create_node(live, track, {"name": name, "type": "Processor", "contract": cname}).status_code == 201
    assert _create_node(live, track, {"name": name, "type": "Processor", "contract": cname}).status_code == 409


# ── list / get ───────────────────────────────────────────────────────
def test_list_nodes(live, track):
    r = _node_on_new_contract(live, track)
    nid, name = r.json()["id"], r.json()["name"]
    listed = live.get("/nodes/")
    assert listed.status_code == 200
    row = next((n for n in listed.json() if n["id"] == nid), None)
    assert row is not None and row["name"] == name


def test_get_node_returns_full_body(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    nid = _create_node(live, track, {"name": _name(), "type": "Processor", "contract": cname}).json()["id"]
    r = live.get(f"/nodes/{nid}")
    assert r.status_code == 200
    b = r.json()
    assert b["type"] == "Processor"
    assert b["contract"] == cname
    assert b["valid"] is True


def test_get_missing_404(live):
    assert live.get(f"/nodes/{uuid.uuid4().hex}").status_code == 404


# ── update ───────────────────────────────────────────────────────────
def test_update_node_persists(live, track):
    c1, c2 = _name("c1"), _name("c2")
    _create_contract(live, track, _good_contract(c1))
    _create_contract(live, track, _good_contract(c2))
    name = _name()
    nid = _create_node(live, track, {"name": name, "type": "Processor", "contract": c1}).json()["id"]

    r = live.put(f"/nodes/{nid}", json={"name": name, "type": "Processor", "contract": c2,
                                        "code_submission": "def run(configs=None, **ports):\n    return {}"})
    assert r.status_code == 200
    assert r.json()["valid"] is True
    assert live.get(f"/nodes/{nid}").json()["contract"] == c2   # change persisted


def test_update_rename_409(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    name = _name()
    nid = _create_node(live, track, {"name": name, "type": "Processor", "contract": cname}).json()["id"]
    r = live.put(f"/nodes/{nid}", json={"name": _name("renamed"), "type": "Processor", "contract": cname})
    assert r.status_code == 409


def test_update_missing_404(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    r = live.put(f"/nodes/{uuid.uuid4().hex}", json={"name": _name(), "type": "Processor", "contract": cname})
    assert r.status_code == 404


# ── validate ─────────────────────────────────────────────────────────
def test_validate_reports_invalid_by_name(live, track):
    cname = _name("cnt")
    _create_contract(live, track, _good_contract(cname))
    good = _name("good")
    _create_node(live, track, {"name": good, "type": "Processor", "contract": cname})
    bad = _name("bad")
    _create_node(live, track, {"name": bad, "type": "Processor", "contract": "MissingContract"})

    r = live.get("/nodes/validate")
    assert r.status_code == 200
    b = r.json()
    assert b["valid"] is False              # at least our bad node is invalid
    assert good not in b["invalid"]
    assert bad in b["invalid"]
    assert any("MissingContract" in e for e in b["invalid"][bad])


# ── palette (GET /node-types) ────────────────────────────────────────
def test_valid_node_appears_in_palette(live, track):
    # The frontend palette is GET /node-types (static dev catalog + the user's
    # dynamic catalog). A freshly created valid node must show up there, keyed by
    # its name as `type`, flagged valid with its ports surfaced.
    sname = _name("PaletteSchema")
    _create_schema(live, track, sname, {"v": "int"})
    cname = _name("PaletteCnt")
    _create_contract(live, track, {"name": cname, "input_ports": {"in": sname},
                                   "output_slots": {"out": sname}, "config_schema": None})
    nname = _name("PaletteNode")
    assert _create_node(live, track, {"name": nname, "type": "Processor", "contract": cname}).json()["valid"] is True

    palette = live.get("/node-types/")
    assert palette.status_code == 200
    entry = next((n for n in palette.json()["nodes"] if n["type"] == nname), None)
    assert entry is not None, "created node missing from palette"
    assert entry["valid"] is True
    assert [p["name"] for p in entry["inputs"]] == ["in"]
    assert [s["name"] for s in entry["outputs"]] == ["out"]


def test_invalid_node_appears_in_palette_flagged(live, track):
    # An invalid user node (missing contract) still shows in the palette — port-less
    # and valid=false — so the user can see and fix it rather than it vanishing.
    nname = _name("BrokenPaletteNode")
    _create_node(live, track, {"name": nname, "type": "Processor", "contract": "NoSuchContract"})
    palette = live.get("/node-types/")
    entry = next((n for n in palette.json()["nodes"] if n["type"] == nname), None)
    assert entry is not None
    assert entry["valid"] is False
    assert entry["inputs"] == [] and entry["outputs"] == []


# ── delete ───────────────────────────────────────────────────────────
def test_delete_node(live, track):
    nid = _node_on_new_contract(live, track).json()["id"]
    assert live.delete(f"/nodes/{nid}").status_code == 204
    assert live.get(f"/nodes/{nid}").status_code == 404


def test_delete_missing_404(live):
    assert live.delete(f"/nodes/{uuid.uuid4().hex}").status_code == 404


def test_delete_contract_strands_node(live, track):
    # A node goes invalid when the contract it references is deleted — the cross-store
    # scenario the frontend handles by re-validating nodes after a contract delete.
    cname = _name("cnt")
    cid = _create_contract(live, track, _good_contract(cname)).json()["id"]
    name = _name("orphan")
    n = _create_node(live, track, {"name": name, "type": "Processor", "contract": cname})
    assert n.json()["valid"] is True                 # valid while the contract exists
    nid = n.json()["id"]

    assert live.delete(f"/contracts/{cid}").status_code == 204

    assert name in live.get("/nodes/validate").json()["invalid"]
    got = live.get(f"/nodes/{nid}").json()
    assert got["valid"] is False
    assert any(cname in e for e in got["validation_errors"])
