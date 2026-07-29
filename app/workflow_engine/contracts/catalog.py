"""Introspects developer-registered NodeContracts into a JSON-serializable catalog
consumed by the frontend (GET /contract-types). Mirrors the schema catalog
(schemas/catalog.py) and the node catalog (nodes/catalog/catalog.py): a cached
static catalog of the dev-registered contracts plus a cheap ETag for conditional GETs.
"""
from functools import lru_cache
import hashlib
import json

from .registry import all_contracts
# reuse the node catalog's renderers: a NodeContract carries the same
# input_ports/output_slots/config_schema shape a node's cls.contract does.
from ..nodes.catalog import _fields_of, _config_fields, _registered_schema_name


def _build_spec(name: str, contract) -> dict:
    # "schema" is the port's REGISTERED schema name — plain for leaf models ("IntBox"),
    # and the registered alias for generics ("FolderRef", not "Collection[FileRef]"),
    # so the frontend can match it against the schema catalog (incl. opaque_refs, which
    # keys off registered names). The frontend keys role-colouring + the dev read-only
    # view off it.
    return {
        "type": name,
        "category": "developer",
        "inputs": [{"name": port, "schema": _registered_schema_name(model), "fields": _fields_of(model)} for port, model in contract.input_ports.items()],
        "outputs": [{"name": slot, "schema": _registered_schema_name(model), "fields": _fields_of(model)} for slot, model in contract.output_slots.items()],
        "config_schema": contract.config_schema.__name__ if contract.config_schema else None,
        "configFields": _config_fields(contract.config_schema),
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
