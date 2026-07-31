"""Introspects developer + user schemas into a JSON-serializable catalog consumed
by the frontend (GET /schema-types). Mirrors the node catalog (nodes/catalog/catalog.py):
a cached static catalog of the developer-registered schemas and a per-request dynamic
catalog of the user's DB schemas, plus a cheap ETag for conditional GETs.
"""
from functools import lru_cache
import hashlib
import json

from sqlalchemy.orm import Session
from .registry import all_schemas, SCALARS, CONTAINERS
from app.db.repositories.schemas import list_all_schemas, collection_schema_version
from app.workflow_engine.nodes.catalog import _fields_full, _OPAQUE_REFS, _type_name  # full-field render + opaque handle names + display type


def _spec_name(spec) -> str:
    """Render a user field type-spec as a display string: a scalar/model name
    ("int", "FileRef") passes through; a container {"container","arg"} becomes
    "list[IntBox]"."""
    if isinstance(spec, str):
        return spec
    try:
        return f"{spec['container']}[{_spec_name(spec['arg'])}]"
    except (KeyError, TypeError):
        return str(spec)


def _build_dev_spec(name: str, cls) -> dict:
    # Full fields here (id/bucket/key/... for FileRef): the schema-creation view
    # inspects the real shape. Node-facing views collapse via _OPAQUE_REFS instead.
    spec = {"name": name, "fields": _fields_full(cls), "category": "developer"}
    # A schema registered as an alias of a generic — FolderRef = Collection[FileRef]
    # — has a class __name__ ("Collection[FileRef]") that differs from its registered
    # name. Surface that display type: _fields_full flattened it to `items: list[FileRef]`,
    # which loses the is-a-Collection relationship the dependency graph draws from.
    display = _type_name(cls)
    if display != name:
        spec["alias"] = display
    return spec


def _build_user_spec(name: str, fields: dict) -> dict:
    return {
        "name": name,
        "fields": [{"name": f, "type": _spec_name(s)} for f, s in fields.items()],
        "category": "user",
    }


# Developer schemas come from the registry and never change at runtime, so build
# the static catalog once and cache it. Only the dynamic (user) catalog is rebuilt
# per request — see build_dynamic_schema_catalog.
@lru_cache(maxsize=1)
def build_static_schema_catalog() -> dict:
    """Every developer-registered schema (@register_schema), with rendered fields,
    plus the primitive scalar and container type names (registry.SCALARS/CONTAINERS)
    so the frontend can tell references apart from primitives without hardcoding."""
    schemas = [_build_dev_spec(name, cls) for name, cls in all_schemas().items()]
    return {
        "categories": ["developer"] if schemas else [],
        "schemas": schemas,
        "scalars": list(SCALARS),
        "containers": list(CONTAINERS),
        # Opaque payload handles (schema name -> palette label). The schema fields
        # above are full; node-facing views (e.g. the code editor's field tree)
        # use this to collapse these back to a single handle instead of exploding.
        "opaque_refs": dict(_OPAQUE_REFS),
    }


def build_dynamic_schema_catalog(db: Session, user_id: str) -> dict:
    """The user's saved schemas — rebuilt every call so it reflects the current
    rows (additions, edits, deletes)."""
    schemas = [_build_user_spec(r.name, r.fields) for r in list_all_schemas(db, user_id=user_id)]
    return {"categories": ["user"] if schemas else [], "schemas": schemas}


@lru_cache(maxsize=1)
def _static_schema_catalog_version() -> str:
    """Short hash of the (immutable-at-runtime) developer catalog. Busts the ETag
    when the registered schemas change on redeploy."""
    blob = json.dumps(build_static_schema_catalog(), sort_keys=True, default=str)
    return hashlib.md5(blob.encode()).hexdigest()[:8]


def schema_catalog_etag(db: Session, user_id: str) -> str:
    """Fingerprint of what GET /schema-types would return for this user, computed
    WITHOUT rebuilding the dynamic catalog: static-code hash + the user's schema
    (count, last-modified). Lets the router 304 when nothing changed."""
    count, last = collection_schema_version(db, user_id=user_id)
    return f'"{_static_schema_catalog_version()}-{count}-{last.isoformat() if last else 0}"'
