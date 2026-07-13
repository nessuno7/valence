"""Live-HTTP tests for the schema catalog API (GET /schema-types).

Hits an ACTUAL running server. Start the app first; if unreachable the module
skips. Override the target with SCHEMA_API_URL (default http://localhost:8000).

Covers the static (developer) catalog, the ETag/304 conditional-GET path, and the
dynamic (user) catalog picking up a freshly created schema.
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


# ── static (developer) catalog ──────────────────────────────────────

def test_schema_types_returns_developer_catalog(live):
    r = live.get("/schema-types/")
    assert r.status_code == 200
    body = r.json()
    assert "developer" in body["categories"]
    assert len(body["schemas"]) >= 12     # the registered developer schemas

    by_name = {s["name"]: s for s in body["schemas"]}
    # Collection is a container (registry.CONTAINERS), not a leaf schema, so it must
    # NOT appear in the schema catalog — it's referenced as list/Collection[...] instead.
    assert "Collection" not in by_name
    fileref = by_name.get("FileRef")
    assert fileref is not None
    assert fileref["category"] == "developer"
    # fields render as [{name, type}] entries
    assert all({"name", "type"} <= set(f) for f in fileref["fields"])


def test_schema_types_etag_304(live):
    r1 = live.get("/schema-types/")
    etag = r1.headers.get("ETag")
    assert etag                                   # ETag must be present
    r2 = live.get("/schema-types/", headers={"If-None-Match": etag})
    assert r2.status_code == 304                  # unchanged -> conditional GET short-circuits


# ── dynamic (user) catalog ──────────────────────────────────────────

def test_created_schema_appears_as_user_category(live):
    name = f"test_cat_{uuid.uuid4().hex[:8]}"
    created = live.post("/schemas/", json={"name": name, "fields": {"a": "int"}})
    assert created.status_code == 201
    # Left in the dev DB (uuid-unique name) so it stays visible in the frontend.
    body = live.get("/schema-types/").json()
    entry = next((s for s in body["schemas"] if s["name"] == name), None)
    assert entry is not None
    assert entry["category"] == "user"
    assert entry["fields"] == [{"name": "a", "type": "int"}]
    assert "user" in body["categories"]
