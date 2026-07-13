"""Introspects developer-registered NodeContracts into a JSON-serializable catalog
consumed by the frontend (GET /contract-types). Mirrors the schema catalog
(schemas/catalog.py) and the node catalog (nodes/catalog/catalog.py): a cached
static catalog of the dev-registered contracts plus a cheap ETag for conditional GETs.

Dev contracts are fixed at import time (no per-user DB rows, unlike schemas/nodes),
so there's no dynamic half — the static catalog is the whole payload.
"""
from functools import lru_cache
import enum
import hashlib
import json

from pydantic_core import PydanticUndefined

from .registry import all_contracts
# reuse the node catalog's renderers: a NodeContract carries the same
# input_ports/output_slots/config_schema shape a node's cls.contract does.
from ..nodes.catalog.catalog import _fields_of, _config_kind, _humanize


def _config_fields_of(schema) -> list[dict]:
    """Config form fields from a contract's config_schema. Mirrors
    nodes/catalog/catalog.py::_config_fields but takes the schema directly — a
    standalone dev contract has no owning node class / config_labels."""
    if schema is None:
        return []
    fields: list[dict] = []
    for fname, info in schema.model_fields.items():
        ann = info.annotation
        field = {"kind": _config_kind(ann), "name": fname, "label": _humanize(fname)}
        # Enum-typed fields render as a dropdown: emit kind "select" + the choices.
        if isinstance(ann, type) and issubclass(ann, enum.Enum):
            field["kind"] = "select"
            field["options"] = [e.value for e in ann]
        if info.default is not PydanticUndefined:
            field["default"] = info.default.value if isinstance(info.default, enum.Enum) else info.default
        fields.append(field)
    return fields


def _build_spec(name: str, contract) -> dict:
    # "schema" is the port's schema name (model.__name__) — plain for leaf models
    # ("IntBox"), readable for generics ("Collection[FileRef]"); the frontend keys
    # role-colouring and the dev read-only view off it.
    return {
        "type": name,
        "category": "developer",
        "inputs": [{"name": port, "schema": model.__name__, "fields": _fields_of(model)} for port, model in contract.input_ports.items()],
        "outputs": [{"name": slot, "schema": model.__name__, "fields": _fields_of(model)} for slot, model in contract.output_slots.items()],
        "config_schema": contract.config_schema.__name__ if contract.config_schema else None,
        "configFields": _config_fields_of(contract.config_schema),
    }


# Dev contracts come from the registry and never change at runtime, so build the
# catalog once and cache it.
@lru_cache(maxsize=1)
def build_static_contract_catalog() -> dict:
    """Every developer-registered NodeContract, with rendered ports/config."""
    contracts = [_build_spec(name, c) for name, c in all_contracts().items()]
    return {"categories": ["developer"] if contracts else [], "contracts": contracts}


@lru_cache(maxsize=1)
def _static_contract_catalog_version() -> str:
    """Short hash of the (immutable-at-runtime) dev-contract catalog. Busts the
    ETag when the registered contracts change on redeploy."""
    blob = json.dumps(build_static_contract_catalog(), sort_keys=True, default=str)
    return hashlib.md5(blob.encode()).hexdigest()[:8]


def contract_catalog_etag() -> str:
    """Fingerprint of what GET /contract-types would return. Purely static (no
    per-user rows), so it's just the static-code hash — lets the router 304."""
    return f'"{_static_contract_catalog_version()}"'
