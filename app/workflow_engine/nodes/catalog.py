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


def _fields_of(model: type[BaseModel]) -> list[dict]:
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
    # Every output slot carries the same output_schema, so reuse one field list.
    out_fields = _fields_of(contract.output_schema)
    outputs = [{"name": slot, "fields": out_fields} for slot in contract.output_slots]
    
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
    


def build_catalog() -> dict:
    """Full node palette: ordered categories + every registered node's spec."""
    nodes = [_build_spec(name, cls) for name, cls in all_nodes().items()]

    # Category order = first appearance in registration order (see
    # nodes/__init__.py import order). No hand-maintained list to keep in sync.
    categories: list[str] = []
    for spec in nodes:
        if spec["category"] not in categories:
            categories.append(spec["category"])

    return {"categories": categories, "nodes": nodes}
