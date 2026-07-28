"""Resource-binding coverage — every layer below the executor, all deterministic
(no live Temporal, no real target DB):

  1. credential store   — encrypt/decrypt round-trip; repo stores ciphertext only;
                          the secret getter decrypts for the owner alone
  2. /resources/db-connections    — create/list/delete never leak the password
  3. resolver registry  — existence check (owned / bad id / unknown kind), kind
                          dispatch, and per-conn_id engine caching
  4. builder validation — a node binding a non-existent credential is rejected

The `db` / `client` fixtures come from tests/conftest.py (in-memory sqlite + the
FastAPI app with a mocked Temporal). A valid CREDENTIALS_ENCRYPTION_KEY must be in
the environment (the Makefile test target sets one) so Fernet can build.
"""
from functools import partial

import pytest

from app.core.security import encrypt, decrypt
from app.db.enums import Dialect
from app.db.repositories.resources import db_connections as repo
from app.workflow_engine.core.binding import ResourceRef, default_binding_pool
from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from app.workflow_engine.bindings.registry import ref_exists, resolve_binding
from app.workflow_engine.bindings import db as db_binding
from app.workflow_engine.builders.graphs.graph_builder import GraphBuilder, Err
from app.workflow_engine.nodes.registry import registry
from app.workflow_engine.nodes.registry import resolve
from tests.helpers import no_subgraph_lookup, all_refs_valid

USER = "user_dev_001"      # == MOCK_USER_ID, what the API + repo read
OTHER = "user_other"

_CONN = {
    "name": "sales",
    "dialect": "postgresql",
    "host": "db.example.com",
    "database": "sales",
    "username": "ro",
    "password": "pw-123",
}


def _save(db, **over):
    kw = dict(user_id=USER, dialect=Dialect.POSTGRESQL, **{k: v for k, v in _CONN.items() if k != "dialect"})
    kw.update(over)
    return repo.save_db_conn(db, **kw)


# ─────────────────────────────────────────────────────────────────────────────
# 1. credential store — encryption + repo
# ─────────────────────────────────────────────────────────────────────────────

def test_encrypt_round_trips_and_hides_plaintext():
    token = encrypt("pw-123")
    assert token != "pw-123"                 # stored value is ciphertext, not the password
    assert decrypt(token) == "pw-123"        # ...but reversible


def test_repo_stores_ciphertext_not_plaintext(db):
    row = _save(db)
    assert row.password_encrypted != "pw-123"
    assert decrypt(row.password_encrypted) == "pw-123"
    assert row.dialect_driver == "postgresql+psycopg2"   # "+driver" is code-derived


def test_secret_getter_decrypts_for_owner_only(db):
    row = _save(db)
    assert repo.get_connection_secret(db, id=row.id, user_id=USER) == "pw-123"
    assert repo.get_connection_secret(db, id=row.id, user_id=OTHER) is None   # user-scoped
    assert repo.get_db_conn(db, id=row.id, user_id=OTHER) is None


# ─────────────────────────────────────────────────────────────────────────────
# 2. /resources/db-connections — the secret never leaves the server
# ─────────────────────────────────────────────────────────────────────────────

def test_router_create_and_list_never_expose_secret(client):
    r = client.post("/resources/db-connections", json=_CONN)
    assert r.status_code == 200, r.text
    created = r.json()
    assert "password" not in created and "password_encrypted" not in created
    assert created["dialect_driver"] == "postgresql+psycopg2"

    listed = client.get("/resources/db-connections").json()
    assert listed and all(
        "password" not in c and "password_encrypted" not in c for c in listed
    )


def test_router_delete_round_trip(client):
    cid = client.post("/resources/db-connections", json=_CONN).json()["id"]
    assert client.delete(f"/resources/db-connections/{cid}").status_code == 200
    assert client.get("/resources/db-connections").json() == []
    assert client.delete(f"/resources/db-connections/{cid}").status_code == 404   # gone


# ─────────────────────────────────────────────────────────────────────────────
# 3. resolver registry — existence, dispatch, engine caching
# ─────────────────────────────────────────────────────────────────────────────

def test_ref_exists_true_for_owned_false_otherwise(db):
    row = _save(db)
    assert ref_exists(ResourceRef(kind="db", alias="x", id=row.id), USER, db) is True
    assert ref_exists(ResourceRef(kind="db", alias="x", id="nope"), USER, db) is False
    assert ref_exists(ResourceRef(kind="db", alias="x", id=row.id), OTHER, db) is False


def test_ref_exists_unknown_kind_raises(db):
    with pytest.raises(KeyError):
        ref_exists(ResourceRef(kind="quantum", alias="x", id="1"), USER, db)


def test_resolve_binding_dispatches_by_kind():
    assert resolve_binding("db") is db_binding.resolve_db
    with pytest.raises(KeyError):
        resolve_binding("quantum")


def test_get_engine_caches_one_per_conn_id(monkeypatch):
    # Build a sentinel per conn_id without touching a real DB; assert the cache
    # returns the same object per id and builds each id exactly once.
    built: list[str] = []

    def fake_build(conn_id, user_id):
        built.append(conn_id)
        return object()

    monkeypatch.setattr(db_binding, "_build_engine", fake_build)
    db_binding._engines.clear()
    try:
        e1 = db_binding.get_engine("c1", USER)
        e2 = db_binding.get_engine("c1", USER)
        e3 = db_binding.get_engine("c2", USER)
        assert e1 is e2 and e1 is not e3
        assert built == ["c1", "c2"]         # built once per conn_id, cached thereafter
    finally:
        db_binding._engines.clear()


# ─────────────────────────────────────────────────────────────────────────────
# 4. builder validation — reject a binding pointing at a missing credential
# ─────────────────────────────────────────────────────────────────────────────

def _sink_binding_errors(db, ref: ResourceRef) -> list[str]:
    """Validate a minimal t1→sink graph whose sink carries `ref` under alias 'x';
    return the flat error list."""
    b = GraphBuilder(no_subgraph_lookup, partial(ref_exists, user_id=USER, db=db), registry)
    b._nodes = {
        "t1": NodeDef(id="t1", type="v1_trigger_1"),
        "sink": NodeDef(id="sink", type="v1_sink", bindings={"x": ref}),
    }
    b._edges = [EdgeDef(from_node_id="t1", from_slot="default", to_node_id="sink", to_port="default")]
    result = b.validate_with_errors()
    return result.errors if isinstance(result, Err) else []


def test_builder_rejects_binding_kind_mismatch(db, monkeypatch):
    # Declare slot 'x' as an llm slot, then bind a db → kind mismatch.
    monkeypatch.setattr(resolve("v1_sink"), "binding_kinds", {"x": "llm"})
    errors = _sink_binding_errors(db, ResourceRef(kind="db", alias="x", id="whatever"))
    assert any("expects kind 'llm'" in e for e in errors), errors


def test_builder_rejects_binding_with_unknown_id(db, monkeypatch):
    # Declared + kind-matched, but the credential id doesn't exist → existence error.
    monkeypatch.setattr(resolve("v1_sink"), "binding_kinds", {"x": "db"})
    errors = _sink_binding_errors(db, ResourceRef(kind="db", alias="x", id="does-not-exist"))
    assert any("No resource saved" in e for e in errors), errors


def test_builder_accepts_declared_matching_existing_binding(db, monkeypatch):
    # Declared 'x' as db, kind matches, credential exists → no binding error.
    row = _save(db)
    monkeypatch.setattr(resolve("v1_sink"), "binding_kinds", {"x": "db"})
    errors = _sink_binding_errors(db, ResourceRef(kind="db", alias="x", id=row.id))
    assert not any(
        ("binding slot" in e) or ("expects kind" in e) or ("No resource saved" in e)
        for e in errors
    ), errors


# ─────────────────────────────────────────────────────────────────────────────
# 5. graph store binding — file nodes declare {"store": "s3"}; the builder resolves
#    it against the effective pool (graph pool seeded like the API does), warns on a
#    subgraph override, and skips the ownership check for the platform default.
# ─────────────────────────────────────────────────────────────────────────────

def _graph_errors(b: GraphBuilder) -> list[str]:
    result = b.validate_with_errors()
    return result.errors if isinstance(result, Err) else []


def _file_graph(**bindings) -> GraphBuilder:
    """A minimal file_trigger → file_head_sink graph. `bindings` seeds b._bindings,
    mirroring how the API seeds the graph store pool."""
    b = GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
    b._nodes = {
        "t": NodeDef(id="t", type="v1_file_trigger"),
        "sink": NodeDef(id="sink", type="v1_file_head_sink"),
    }
    b._edges = [EdgeDef(from_node_id="t", from_slot="default", to_node_id="sink", to_port="default")]
    b._bindings = dict(bindings)
    return b


def test_missing_store_binding_errors():
    # File sink requires an 's3' store, but the pool is empty (unseeded) → missing.
    errors = _graph_errors(_file_graph())
    assert any("missing required binding for slot 'store'" in e for e in errors), errors


def test_wrong_kind_store_binding_errors():
    # Pool binds 'store' to a db ref → kind mismatch against the file node's s3 slot.
    errors = _graph_errors(_file_graph(store=ResourceRef(kind="db", alias="store", id="whatever")))
    assert any("expects kind 's3'" in e and "got 'db'" in e for e in errors), errors


def test_platform_default_store_needs_no_credential_row():
    # Seeded with the platform default (id='default', a .env sentinel, not a DB row):
    # the store slot resolves and is NOT rejected by the ownership check.
    errors = _graph_errors(_file_graph(**default_binding_pool({})))
    assert not any("store" in e for e in errors), errors


def test_subgraph_overriding_store_warns():
    # Parent uses the platform default store; the child subgraph binds a DIFFERENT s3
    # store → a non-blocking conflict WARNING (not an error).
    child = SubgraphDef(
        nodes={"c": NodeDef(id="c", type="v1_proc_1")},
        edges=[],
        resources={"store": ResourceRef(kind="s3", alias="store", id="other-bucket")},
    )
    lookup = lambda sid: child if sid == "child-id" else None

    b = GraphBuilder(lookup, all_refs_valid, registry).add_node("sg", "base_subgraph", config={"subgraph_id": "child-id"})
    b._bindings = default_binding_pool({})                 # parent store = platform default
    b.validate_with_errors()
    assert any("overrides inherited 'store'" in w for w in b._warnings), b._warnings


# ─────────────────────────────────────────────────────────────────────────────
# 6. optional bindings — the HTTP node's 'auth' slot is optional: absent is fine,
#    but a present ref is still kind-validated like a required slot.
# ─────────────────────────────────────────────────────────────────────────────

def _http_binding_check(bindings=None) -> tuple[list[str], list[str]]:
    """Run validate_node_bindings on a single v1_http_node carrying `bindings`;
    return (errors, warnings)."""
    b = GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
    b._bindings = default_binding_pool({})   # the HTTP node's required 'store' slot is filled by the platform default, as in any real graph
    errors: list[str] = []
    b.validate_node_bindings(NodeDef(id="http", type="v1_http_node", bindings=bindings or {}), errors)
    return errors, b._warnings


def _http_binding_errors(bindings=None) -> list[str]:
    return _http_binding_check(bindings)[0]


def test_http_optional_auth_absent_is_ok_but_warns():
    # No auth attached → NOT a hard error, but the unfilled optional slot is flagged
    # as a warning.
    errors, warnings = _http_binding_check()
    assert errors == []
    assert any("optional binding for slot 'auth'" in w for w in warnings), warnings


def test_http_optional_auth_present_is_kind_validated():
    # Attach a db ref under the optional 'auth' slot → still rejected on kind
    # (optional ≠ unvalidated).
    errors = _http_binding_errors({"auth": ResourceRef(kind="db", alias="auth", id="whatever")})
    assert any("expects kind 'http_auth'" in e and "got 'db'" in e for e in errors), errors
