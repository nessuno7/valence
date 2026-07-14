"""Nested container type-specs in user schemas — end to end.

Two layers of coverage over the same schema chain:
  1. API: create each schema through the real /schemas endpoints (FastAPI
     TestClient, in-memory DB — same pattern as tests/test_graphs_api.py) and
     check the API's validity verdict.
  2. Materialization: build_models() turns the stored specs into real Pydantic
     models — the only path that actually constructs list[...] / Collection[...],
     which the API's valid flag (references + cycles only) does not exercise.
"""
import app.workflow_engine.dev.nodes  # noqa: F401 — registers dev schemas + the Collection container

from app.workflow_engine.schemas.materialize import build_models

# IntBox is a registered developer schema: {value: int}.
DEV = "IntBox"

# Ordered so every reference already exists when a schema is created — the create
# endpoint 422s on a direct reference to an unknown type.
CHAIN: list[tuple[str, dict]] = [
    ("leaf",     {"n": "int"}),                                              # plain user schema
    ("schema_a", {"items": {"container": "Collection", "arg": DEV}}),        # Collection of dev schema
    ("schema_b", {"items": {"container": "Collection", "arg": "leaf"}}),     # Collection of user schema
    ("schema_c", {"items": {"container": "Collection", "arg": "schema_a"}}), # Collection of schema_a
    ("schema_d", {"items": {"container": "list",       "arg": "schema_c"}}), # list of schema_c
    ("schema_e", {"items": {"container": "Collection", "arg": "schema_b"}}), # Collection of schema_b
    ("schema_f", {"items": {"container": "list",       "arg": "schema_d"}}), # list of schema_d
]
DEFS = dict(CHAIN)


def _create(client, name: str, fields: dict):
    return client.post("/schemas/", json={"name": name, "fields": fields})


def _create_chain(client) -> dict[str, str]:
    """Create the whole chain in dependency order; assert each is saved valid."""
    ids: dict[str, str] = {}
    for name, fields in CHAIN:
        r = _create(client, name, fields)
        assert r.status_code == 201, (name, r.status_code, r.text)
        body = r.json()
        assert body["valid"] is True, (name, body["validation_errors"])
        ids[name] = body["id"]
    return ids


# ── create + validate via the API ───────────────────────────────────

def test_each_nested_container_schema_valid_on_create(client):
    _create_chain(client)


def test_validate_all_reports_chain_valid(client):
    _create_chain(client)
    r = client.get("/schemas/validate")
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is True, body["validation_errors"]


def test_get_reports_deepest_schema_valid(client):
    ids = _create_chain(client)
    r = client.get(f"/schemas/{ids['schema_f']}")
    assert r.status_code == 200
    assert r.json()["valid"] is True


def test_invalid_endpoint_lists_none_for_valid_chain(client):
    _create_chain(client)
    r = client.get("/schemas/validate")
    assert r.status_code == 200
    assert r.json()["invalid"] == {}


# ── API error branches ──────────────────────────────────────────────

def test_collection_of_unknown_type_422(client):
    # Collection wrapping a non-existent type is a direct unknown ref -> 422.
    r = _create(client, "bad_coll", {"x": {"container": "Collection", "arg": "Nope"}})
    assert r.status_code == 422


def test_unknown_container_saved_invalid(client):
    # 'set' isn't a registered container, but its arg ('int') is known, so this
    # isn't a direct unknown ref: it saves (201) and is flagged invalid instead.
    r = _create(client, "bad_container", {"x": {"container": "set", "arg": "int"}})
    assert r.status_code == 201
    body = r.json()
    assert body["valid"] is False
    assert any("container" in e for e in body["validation_errors"]), body["validation_errors"]


# ── materialization (build_models) ──────────────────────────────────

def test_build_models_materializes_whole_chain():
    models = build_models(DEFS, user_id="test_nested_build")
    for name in DEFS:
        assert name in models, name


def test_collection_of_dev_schema_roundtrips():
    models = build_models(DEFS, user_id="test_nested_dev")
    a = models["schema_a"](items={"items": [{"value": 1}, {"value": 2}]})
    assert [x.value for x in a.items.items] == [1, 2]


def test_list_of_user_schema_roundtrips():
    models = build_models(DEFS, user_id="test_nested_list")
    # schema_d = list[schema_c], schema_c = Collection[schema_a], schema_a = Collection[IntBox]
    d = models["schema_d"](
        items=[{"items": {"items": [{"items": {"items": [{"value": 7}]}}]}}]
    )
    assert d.items[0].items.items[0].items.items[0].value == 7


def test_deep_nested_user_and_dev_mix_roundtrips():
    models = build_models(DEFS, user_id="test_nested_deep")
    # schema_e = Collection[schema_b], schema_b = Collection[leaf], leaf = {n: int}.
    # Each Collection wraps its elements under "items", so schema_b nests one more level.
    e = models["schema_e"](items={"items": [{"items": {"items": [{"n": 3}]}}]})
    assert e.items.items[0].items.items[0].n == 3
