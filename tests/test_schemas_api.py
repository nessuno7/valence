"""Live-HTTP tests for the schema CRUD API (app/api/routers/schemas.py).

These hit an ACTUAL running server (not TestClient) and mutate the real dev DB
under MOCK_USER_ID. ALL created schemas are LEFT in the DB (valid and invalid,
uuid-unique names so reruns don't collide) so they're visible in the frontend —
the broken ones flagged red. Start the app first (e.g. `uvicorn app.main:app`);
if it isn't reachable the whole module skips.
Override the target with SCHEMA_API_URL (default http://localhost:8000).

Coverage: every endpoint, every 4xx branch, and both exception paths
(SchemaValidationError -> 422, and the save-invalid-and-flag path -> 201/200 with
valid=false).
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
        c.get("/schema-types/")
    except httpx.ConnectError:
        c.close()
        pytest.skip(f"app not running at {BASE_URL} — start it, then rerun")
    yield c
    c.close()


@pytest.fixture
def track(live):
    """Collects created (id, name) pairs but deletes NOTHING — every created
    schema (valid AND invalid) is left in the dev DB so it shows up in the
    frontend, with the broken ones flagged red. Safe because validate_single_schema
    is scoped to a schema's own dependency subtree, so a lingering broken schema no
    longer flags unrelated creates (see schema_builder.py). Names are uuid-unique so
    reruns never collide; `make venv-test` resets the DB before each run."""
    ids: list[tuple[str, str]] = []
    yield ids


def _name(prefix: str = "s") -> str:
    # unique per call so reruns / leftover rows never collide on the name key
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _create(live, track, name: str, fields: dict) -> httpx.Response:
    r = live.post("/schemas/", json={"name": name, "fields": fields})
    if r.status_code == 201:
        track.append((r.json()["id"], name))
    return r


# ── create ──────────────────────────────────────────────────────────

def test_create_scalar_fields_201_valid(live, track):
    r = _create(live, track, _name(), {"amount": "int", "label": "str"})
    assert r.status_code == 201
    body = r.json()
    assert "id" in body and body["valid"] is True
    assert body["validation_errors"] == []


def test_create_referencing_developer_schema_is_valid(live, track):
    # FileRef is a registered developer schema; a ref to it must NOT be flagged.
    r = _create(live, track, _name(), {"doc": "FileRef", "nums": {"container": "list", "arg": "IntBox"}})
    assert r.status_code == 201
    assert r.json()["valid"] is True


def test_create_duplicate_name_409(live, track):
    name = _name()
    assert _create(live, track, name, {"a": "int"}).status_code == 201
    dup = _create(live, track, name, {"a": "int"})
    assert dup.status_code == 409


def test_create_reserved_developer_name_409(live, track):
    # A user cannot shadow a developer schema name.
    r = _create(live, track, "FileRef", {"a": "int"})
    assert r.status_code == 409


def test_create_unknown_ref_422_with_error_list(live, track):
    # SchemaValidationError -> HTTPException(422); detail is a JSON list of messages.
    r = _create(live, track, _name(), {"x": "DoesNotExist"})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert isinstance(detail, list) and detail
    assert "unknown type" in detail[0]


def test_create_self_reference_saved_invalid(live, track):
    # A direct self-ref is present (so no 422), but forms a cycle -> saved, valid=false.
    name = _name()
    r = _create(live, track, name, {"me": name})
    assert r.status_code == 201
    body = r.json()
    assert body["valid"] is False
    assert any("itself" in e or "circular" in e for e in body["validation_errors"])


# ── list ────────────────────────────────────────────────────────────

def test_list_contains_created(live, track):
    name = _name()
    sid = _create(live, track, name, {"a": "int"}).json()["id"]
    r = live.get("/schemas/")
    assert r.status_code == 200
    rows = r.json()
    row = next((x for x in rows if x["id"] == sid), None)
    assert row is not None
    assert row["name"] == name
    assert "updated_at" in row


# ── get ─────────────────────────────────────────────────────────────

def test_get_returns_schema(live, track):
    name = _name()
    fields = {"a": "int", "b": "str"}
    sid = _create(live, track, name, fields).json()["id"]
    r = live.get(f"/schemas/{sid}")
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == name and body["fields"] == fields
    assert body["valid"] is True


def test_get_nonexistent_404(live):
    r = live.get(f"/schemas/{uuid.uuid4().hex}")
    assert r.status_code == 404


def test_get_broken_schema_returns_valid_false_not_422(live, track):
    # Create B, then A referencing B (valid), delete B -> A now dangles.
    # GET must still load A, flagged invalid (read path uses raise_http=False).
    b_name, a_name = _name("b"), _name("a")
    b_id = _create(live, track, b_name, {"x": "int"}).json()["id"]
    a = _create(live, track, a_name, {"ref": b_name})
    assert a.status_code == 201 and a.json()["valid"] is True
    assert live.delete(f"/schemas/{b_id}").status_code == 204

    r = live.get(f"/schemas/{a.json()['id']}")
    assert r.status_code == 200                    # NOT 422
    assert r.json()["valid"] is False
    assert r.json()["validation_errors"]


# ── update ──────────────────────────────────────────────────────────

def test_update_valid_200(live, track):
    name = _name()
    sid = _create(live, track, name, {"a": "int"}).json()["id"]
    r = live.put(f"/schemas/{sid}", json={"name": name, "fields": {"a": "int", "c": "bool"}})
    assert r.status_code == 200
    assert r.json()["valid"] is True


def test_update_nonexistent_404(live):
    r = live.put(f"/schemas/{uuid.uuid4().hex}", json={"name": _name(), "fields": {"a": "int"}})
    assert r.status_code == 404


def test_update_rename_rejected_409(live, track):
    name = _name()
    sid = _create(live, track, name, {"a": "int"}).json()["id"]
    r = live.put(f"/schemas/{sid}", json={"name": _name("other"), "fields": {"a": "int"}})
    assert r.status_code == 409


def test_update_unknown_ref_422(live, track):
    name = _name()
    sid = _create(live, track, name, {"a": "int"}).json()["id"]
    r = live.put(f"/schemas/{sid}", json={"name": name, "fields": {"x": "DoesNotExist"}})
    assert r.status_code == 422
    assert "unknown type" in r.json()["detail"][0]


def test_update_self_reference_saved_invalid(live, track):
    name = _name()
    sid = _create(live, track, name, {"a": "int"}).json()["id"]
    r = live.put(f"/schemas/{sid}", json={"name": name, "fields": {"me": name}})
    assert r.status_code == 200
    assert r.json()["valid"] is False


# ── delete ──────────────────────────────────────────────────────────

def test_delete_204_then_404(live, track):
    sid = _create(live, track, _name(), {"a": "int"}).json()["id"]
    assert live.delete(f"/schemas/{sid}").status_code == 204
    assert live.get(f"/schemas/{sid}").status_code == 404


def test_delete_nonexistent_404(live):
    r = live.delete(f"/schemas/{uuid.uuid4().hex}")
    assert r.status_code == 404


def test_delete_schema_strands_dependent(live, track):
    # Deleting a base schema strands its dependents: their refs now dangle, so
    # they must flag invalid. The stranded dependent is LEFT in the DB as a
    # persistent broken schema (mirrors the frontend's delete → revalidate flow).
    base, dep = _name("base"), _name("dep")
    base_id = _create(live, track, base, {"x": "int"}).json()["id"]
    dep_id = _create(live, track, dep, {"ref": base}).json()["id"]
    assert live.get(f"/schemas/{dep_id}").json()["valid"] is True   # valid while base exists

    assert live.delete(f"/schemas/{base_id}").status_code == 204

    assert dep in live.get("/schemas/validate").json()["invalid"]
    got = live.get(f"/schemas/{dep_id}").json()
    assert got["valid"] is False
    assert got["validation_errors"]


# ── validate-all ────────────────────────────────────────────────────

def test_validate_all_reports_cross_schema_cycle(live, track):
    # Build a cycle A <-> B, then the full validator must report it.
    a_name, b_name = _name("a"), _name("b")
    b_id = _create(live, track, b_name, {"x": "int"}).json()["id"]
    a = _create(live, track, a_name, {"ref": b_name})
    assert a.status_code == 201
    # point B back at A -> cycle; saved invalid (valid=false), not rejected
    upd = live.put(f"/schemas/{b_id}", json={"name": b_name, "fields": {"ref": a_name}})
    assert upd.status_code == 200 and upd.json()["valid"] is False

    r = live.get("/schemas/validate")
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert any("circular" in e for errs in body["invalid"].values() for e in errs)
