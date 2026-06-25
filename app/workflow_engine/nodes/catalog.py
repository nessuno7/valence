"""Introspects registered node classes + their Pydantic contracts into a
JSON-serializable catalog consumed by the frontend (GET /node-types).

This makes the backend registry the single source of truth: a node added under
app/workflow_engine/nodes/* shows up in the UI palette with no frontend edits.
The output shape mirrors the frontend's NodeSpec in frontend/src/nodes/catalog.ts.
"""
from __future__ import annotations

import typing

from pydantic import BaseModel
from pydantic_core import PydanticUndefined

from .registry import all_nodes, resolve
from .file import BaseFileNode
from .sink import BaseCloudSinkNode
from .subgraph import BaseSubgraphNode
from app.db.repositories.subgraphs import list_graphs
from app.db.session import SessionLocal
from ..core.subgraph_def import SubgraphDef
from functools import lru_cache

# TODO: handle missing schema in subgraph (mus fecth from db)

def _type_name(annotation) -> str:
    """Render a Python/Pydantic annotation as a display string (e.g. "list[int]")."""
    origin = typing.get_origin(annotation)
    if origin in (list, set, tuple, frozenset):
        args = typing.get_args(annotation)
        inner = ", ".join(_type_name(a) for a in args) if args else "any"
        return f"{origin.__name__}[{inner}]"
    if isinstance(annotation, type):
        return annotation.__name__
    return str(annotation)


# FileRef / FolderRef are opaque payload handles, not records the user wires up
# field-by-field. Render each as a SINGLE entry (its type) rather than exploding
# the model's scalar fields (id, bucket, key, ...), so a file port shows as just
# a "FileRef" — matching how a folder port reads as one "FolderRef".
_OPAQUE_REFS = {"FileRef": "file", "FolderRef": "folder"}


def _fields_of(model: type[BaseModel]) -> list[dict]:
    label = _OPAQUE_REFS.get(model.__name__)
    if label is not None:
        return [{"name": label, "type": model.__name__}]
    return [
        {"name": name, "type": _type_name(info.annotation)}
        for name, info in model.model_fields.items()
    ]


def _config_kind(annotation) -> str:
    """Map a config field type to a frontend form widget kind.

    The UI only renders scalar inputs; anything non-numeric falls back to a
    text field ("string").
    """
    if annotation is int:
        return "int"
    if annotation is float:
        return "float"
    return "string"


def _humanize(field_name: str) -> str:
    return field_name.replace("_", " ").capitalize()


def _build_spec(type_name: str, cls) -> dict: # cls is the already resolve node class 
    contract = cls.contract

    inputs = [
        {"name": port, "fields": _fields_of(model)}
        for port, model in contract.input_ports.items()
    ]
    # Each output slot carries its own schema (output_slots: slot -> model).
    outputs = [
        {"name": slot, "fields": _fields_of(model)}
        for slot, model in contract.output_slots.items()
    ]
    
    spec = {
        "type": type_name,
        "category": getattr(cls, "category", "other"),
        "label": getattr(cls, "label", "") or type_name,
        "description": getattr(cls, "description", ""),
        "inputs": inputs,
        "outputs": outputs,
        "configFields": [],
    }

    if issubclass(cls, BaseFileNode):
        spec["fileInput"] = True
        spec["supportedFormats"] = cls.supported_formats
        return spec
    elif issubclass(cls, BaseCloudSinkNode):
        # dest_prefix is server-seeded at run start, not user input → no form fields.
        return spec
    else:
        config_fields: list[dict] = []
        if contract.config_schema is not None:
            labels = getattr(cls, "config_labels", {}) or {}
            for fname, info in contract.config_schema.model_fields.items():
                field = {
                    "kind": _config_kind(info.annotation),
                    "name": fname,
                    "label": labels.get(fname, _humanize(fname)),
                }
                # Only forward a default when the contract actually defines one.
                if info.default is not PydanticUndefined:
                    field["default"] = info.default
                config_fields.append(field)
        spec["configFields"] = config_fields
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
    mapping = subgraph_def.mapping
    inputs = [
        {"name": port, "fields": []}
        for port in (mapping.internal_input_mapping if mapping else {})
    ]
    outputs = [
        {"name": slot, "fields": []}
        for slot in (mapping.internal_output_mapping if mapping else {})
    ]

    return {
        "type": f"base_subgraph.{subgraph_id}",
        "category": "subgraph",
        "label": name,
        "description": BaseSubgraphNode.description,
        "inputs": inputs,
        "outputs": outputs,
        "configFields": [],
        "subgraph_id": subgraph_id,
        # mapping is None ⇒ the subgraph was last saved invalid; the palette flags it.
        "valid": mapping is not None,
    }


def build_dynamic_catalog(user_id: str) -> dict:
    """Subgraph palette — rebuilt every call so it reflects the current rows
    (additions, edits, deletes). Lists ALL of the user's subgraphs regardless of
    validity; invalid ones still show (port-less when mapping is None) and only get
    flagged when a graph that uses them is validated/saved."""
    nodes = []
    with SessionLocal() as db:
        for row in list_graphs(db, user_id=user_id):
            subgraph_def = SubgraphDef(nodes=row.nodes, edges=row.edges, mapping=row.mapping)
            nodes.append(_build_spec_subgraph(subgraph_def, row.id, row.name))

    categories = ["subgraph"] if nodes else []
    return {"categories": categories, "nodes": nodes}

