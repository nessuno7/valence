"""Introspects registered node classes + their Pydantic contracts into a
JSON-serializable catalog consumed by the frontend (GET /node-types).

This makes the backend registry the single source of truth: a node added under
app/workflow_engine/nodes/* shows up in the UI palette with no frontend edits.
The output shape mirrors the frontend's NodeSpec in frontend/src/nodes/catalog.ts.
"""
from __future__ import annotations

import enum
import types
import typing

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from .registry import all_nodes, resolve_type
from ..schemas.registry import schema_registry
from .materialize import user_nodes
from ..dev.nodes.special.subgraph import BaseSubgraphNode
from app.db.repositories.subgraphs import list_graphs, collection_version
from app.db.repositories.user_nodes import get_nodes_dict, collection_node_version
from app.db.repositories.contracts import collection_contract_version
from app.db.repositories.schemas import collection_schema_version
from sqlalchemy.orm import Session
from ..core.graphs.subgraph_def import SubgraphDef
from functools import lru_cache
import hashlib
import json

def _type_name(annotation) -> str:
    """Render a Python/Pydantic annotation as a display string (e.g. "list[int]")."""
    if annotation is type(None):
        return "None"
    origin = typing.get_origin(annotation)
    if origin is typing.Literal:
        # Render Literal["a", "b"] as its allowed values joined by " | " (e.g.
        # "a | b") rather than the raw "typing.Literal[...]" repr.
        return " | ".join(str(a) for a in typing.get_args(annotation))
    if origin is typing.Union or origin is types.UnionType:
        # Union / Optional[X] (== X | None): join members with " | ", so
        # Optional[Literal["a", "b"]] reads "a | b | None".
        return " | ".join(_type_name(a) for a in typing.get_args(annotation))
    if origin in (list, set, tuple, frozenset):
        args = typing.get_args(annotation)
        inner = ", ".join(_type_name(a) for a in args) if args else "any"
        return f"{origin.__name__}[{inner}]"
    if isinstance(annotation, type):
        return annotation.__name__
    return str(annotation)


# Opaque payload handles: schemas a node interacts with whole, not field-by-field.
# In node-facing views (palette + code editor) each reads as a single label — a
# file port as "file", an HTTP request/response as its own name — never exploded
# into scalar fields. You reach the payload through the PORT. FolderRef is NOT here:
# it's a Collection[FileRef], so it unpacks to `items` like any other Collection.
# The SCHEMA catalog, by contrast, always shows the real fields (see _fields_full):
# that's where the user inspects the shape itself.
_OPAQUE_REFS = {
    "FileRef": "file",
    "HttpRequestInput": "HttpRequestInput",
    "HttpRequestOutput": "HttpRequestOutput",
}


def _fields_of(model: type[BaseModel]) -> list[dict]:
    label = _OPAQUE_REFS.get(model.__name__)
    if label is not None:
        return [{"name": label, "type": model.__name__}]
    return [
        {"name": name, "type": _type_name(info.annotation)}
        for name, info in model.model_fields.items()
    ]


def _fields_full(model: type[BaseModel]) -> list[dict]:
    """Every field of a model, ALWAYS exploded — FileRef -> id/bucket/key/... —
    ignoring _OPAQUE_REFS. Used by the schema catalog (the schema-creation view),
    where the user needs to see the real structure of the shape they're building."""
    return [
        {"name": name, "type": _type_name(info.annotation)}
        for name, info in model.model_fields.items()
    ]


def _registered_schema_name(model) -> str:
    """The name this model was @register_schema'd under, else its display type.
    A generic like FolderRef = Collection[FileRef] has __name__ 'Collection[FileRef]',
    not its registered 'FolderRef', so match by identity against the registry."""
    for reg_name, cls in schema_registry.items():
        if cls is model:
            return reg_name
    return _type_name(model)


def _port_label(model) -> str:
    """One-line label for a node-palette port: the opaque handle ('file') for
    FileRef, otherwise the schema's name ('FolderRef', 'HttpRequestInput', 'IntBox').
    The palette shows a port's shape by NAME, not its exploded fields."""
    name = _registered_schema_name(model)
    return _OPAQUE_REFS.get(name, name)


def _config_kind(annotation) -> str:
    """Map a config field type to a frontend form widget kind.

    The UI renders scalar inputs only: int/float as number fields, bool as a
    checkbox; anything else falls back to a text field ("string").
    """
    if annotation is bool:        # bool before int: bool is a subclass of int
        return "bool"
    if annotation is int:
        return "int"
    if annotation is float:
        return "float"
    return "string"


def _humanize(field_name: str) -> str:
    return field_name.replace("_", " ").capitalize()


def _config_fields(schema, labels = None) -> list[dict]:
    """Default config form fields, derived from the contract's config_schema.
    Families that take no user config (file upload, server-seeded sinks) blank
    this out via their catalog_extra() override."""
    
    if schema is None:
        return []
    fields: list[dict] = []
    for fname, info in schema.model_fields.items():
        ann = info.annotation
        field = {
            "kind": _config_kind(ann),
            "name": fname,
            "label": labels.get(fname, _humanize(fname)) if labels is not None else _humanize(fname),
        }
        # Enum-typed fields render as a dropdown: emit kind "select" + the choices.
        if isinstance(ann, type) and issubclass(ann, enum.Enum):
            field["kind"] = "select"
            field["options"] = [e.value for e in ann]
        # Only forward a default when the contract actually defines one.
        if info.default is not PydanticUndefined:
            # Enum defaults serialize to their .value so the frontend select matches.
            field["default"] = info.default.value if isinstance(info.default, enum.Enum) else info.default
        fields.append(field)
    return fields


def _build_spec(type_name: str, cls) -> dict: # cls is the already resolve node class
    contract = cls.contract

    # Palette ports collapse to a single schema label ("file", "HttpRequestInput"),
    # NOT their exploded fields — see _port_label. The schema catalog is where the
    # user drills into fields.
    inputs = [
        {"name": port, "schema": _port_label(model)}
        for port, model in contract.input_ports.items()
    ]
    # Each output slot carries its own schema (output_slots: slot -> model).
    outputs = [
        {"name": slot, "schema": _port_label(model)}
        for slot, model in contract.output_slots.items()
    ]

    schema = cls.contract.config_schema
    labels = getattr(cls, "config_labels", {}) or {}
    
    spec = {
        "type": type_name,
        "category": getattr(cls, "category", "other"),
        "color": getattr(cls, "color", None),
        "label": getattr(cls, "label", "") or type_name,
        "description": getattr(cls, "description", ""),
        "inputs": inputs,
        "outputs": outputs,
        "configFields": _config_fields(schema, labels),
        # Named binding slots (alias -> kind) the node accepts; {} ⇒ no binding picker.
        "bindings": dict(getattr(cls, "binding_kinds", {})),
        # Optional slots: same shape, but the picker may be left empty (frontend
        # should label these optional). {} ⇒ none.
        "optionalBindings": dict(getattr(cls, "optional_binding_kinds", {})),
    }
    # Family-specific catalog fields (file upload, server-seeded sinks, …) come
    # from the node class itself — no issubclass branching here. See
    # BaseNode.catalog_extra and its overrides.
    spec.update(cls.catalog_extra())
    return spec


# Static node types come from the registry and never change at runtime, so build
# the palette once and cache it. Only the dynamic (subgraph) catalog is rebuilt
# per request — see build_dynamic_catalog.
@lru_cache(maxsize=1)
def build_static_catalog() -> dict:
    """Full node palette: ordered categories + every registered node's spec."""
    nodes = [_build_spec(name, cls) for name, cls in all_nodes().items() if not issubclass(cls, BaseSubgraphNode)]     

    # Category order = first appearance in registration order (see
    # nodes/__init__.py import order). No hand-maintained list to keep in sync.
    categories: list[str] = []
    for spec in nodes:
        if spec["category"] not in categories:
            categories.append(spec["category"])

    return {"categories": categories, "nodes": nodes}


def _build_spec_subgraph(subgraph_def: SubgraphDef, subgraph_id: str, name: str) -> dict:
    # Each subgraph gets a distinct catalog type "base_subgraph.{subgraph_id}" so the
    # frontend tells them apart by type; on the backend resolve() maps that back to the
    # registered "base_subgraph" class (the specific subgraph rides in
    # config["subgraph_id"]). Ports come from the saved boundary mapping; a subgraph
    # saved invalid has mapping=None → no ports (it can still be a self-contained
    # trigger→sink subgraph that only emits to the UX terminal).
    frontend_fields = subgraph_def.frontend_fields
    inputs = [
        {"name": port, "fields": fields}
        for port, fields in (frontend_fields.get("input_ports", {}).items() if frontend_fields else {})
    ]
    outputs = [
        {"name": slot, "fields": fields}
        for slot, fields in (frontend_fields.get("output_slots",{}).items() if frontend_fields else {})
    ]

    return {
        "type": f"base_subgraph.{subgraph_id}",
        "category": BaseSubgraphNode.category,
        "color": BaseSubgraphNode.color,
        "label": name,
        "description": BaseSubgraphNode.description,
        "inputs": inputs,
        "outputs": outputs,
        "configFields": [],
        "subgraph_id": subgraph_id,
        "bindings": dict(subgraph_def.resources),
        # this is a dict of str -> resource ref
        # mapping is None ⇒ the subgraph was last saved invalid; the palette flags it.
        "valid": subgraph_def.mapping is not None,
    }


def _build_spec_user_node_invalid(name: str, node_def: dict) -> dict:
    # A user node that didn't materialize (unknown base type or a broken/unknown
    # contract): show it port-less and flagged so it's still visible in the palette
    # to fix — mirrors an invalid subgraph (mapping=None). Category/color come from
    # the base type when it resolves, else a neutral default.
    try:
        base = resolve_type(node_def["type"])
        category, color = base.category, base.color
    except KeyError:
        category, color = "other", None
    return {
        "type": name,
        "category": category,
        "color": color,
        "label": node_def.get("label") or name,
        "description": node_def.get("description") or "",
        "inputs": [],
        "outputs": [],
        "configFields": [],
        "bindings": {},
        "valid": False,
    }


def build_dynamic_catalog(db: Session, user_id: str) -> dict:
    """User-defined palette — the user's subgraphs and created nodes, rebuilt every
    call so it reflects the current rows (additions, edits, deletes). Lists ALL of
    them regardless of validity: a subgraph saved invalid shows port-less
    (mapping=None), and a node whose base type or contract doesn't build shows
    port-less + valid=false. Broken entries are flagged so the frontend can render
    them red; they only hard-fail when a graph that uses them is validated/saved."""
    nodes = []
    
    for row in list_graphs(db, user_id=user_id):
        subgraph_def = SubgraphDef(nodes=row.nodes, edges=row.edges, resources=row.resources, mapping=row.mapping, frontend_fields=row.frontend_fields)
        nodes.append(_build_spec_subgraph(subgraph_def, row.id, row.name))

    # A user node's catalog type IS its (unique) name — the same string a graph
    # references it by. Valid nodes materialize with a built contract, so
    # _build_spec introspects full ports/config; the rest show port-less, flagged.
    built = user_nodes(db, user_id)                    # name -> class (valid only)
    for name, node_def in get_nodes_dict(db, user_id=user_id).items():
        if name in built:
            spec = _build_spec(name, built[name])
            spec["valid"] = True
        else:
            spec = _build_spec_user_node_invalid(name, node_def)
        nodes.append(spec)

    # Distinct categories in first-appearance order (subgraphs + user-node families).
    categories: list[str] = []
    for spec in nodes:
        if spec["category"] not in categories:
            categories.append(spec["category"])
    return {"categories": categories, "nodes": nodes}


@lru_cache(maxsize=1)
def _static_catalog_version() -> str:
    """Short hash of the (immutable-at-runtime) static palette. Busts the ETag
    when the node code changes on redeploy, so a cached client isn't left with a
    stale palette after a node's ports/config/color change."""
    blob = json.dumps(build_static_catalog(), sort_keys=True, default=str)
    return hashlib.md5(blob.encode()).hexdigest()[:8]


def catalog_etag(db: Session, user_id: str) -> str:
    """Fingerprint of what GET /node-types would return for this user, computed
    WITHOUT rebuilding the dynamic palette: static-code hash + the user's subgraph,
    node, contract and schema collection versions. A user node's palette entry
    depends on its node def AND the contract/schema it builds from, so a schema or
    contract edit that reshapes a node's ports (or flips its validity) must bust the
    ETag too — mirroring the triple the user_nodes materialization cache gates on.
    Unchanged otherwise → the router can 304."""
    sg = collection_version(db, user_id=user_id)
    node_v = collection_node_version(db, user_id=user_id)
    contract_v = collection_contract_version(db, user_id=user_id)
    schema_v = collection_schema_version(db, user_id=user_id)
    return f'"{_static_catalog_version()}-{sg}-{node_v}-{contract_v}-{schema_v}"'

