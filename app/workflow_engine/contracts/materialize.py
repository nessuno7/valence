from ..core.contract import NodeContract
from ..schemas.materialize import user_models
from ..schemas.registry import _schema_registry as dev_schemas
from sqlalchemy.orm import Session
from app.db.repositories.contracts import get_contract_dict, collection_contract_version as contract_version
from app.db.repositories.schemas import collection_schema_version as schema_version
from ..schemas.materialize import single_build_helper



_user_contract_cache: dict[str, dict[str, NodeContract]] = {}  # {user_id: {name: NodeContract}}


def build_contracts(db: Session, defs: dict[str, dict], user_id) -> dict[str, NodeContract]:
    user_schema = user_models(db, user_id)            # user's built schema models (also populates their cache)
    known = {**dev_schemas, **user_schema}        # name -> model; names are unique across dev/user
    cache: dict[str, NodeContract] = {}
    for name, c in defs.items():
        try:
            cache[name] = NodeContract(
                input_ports={port: known[s] for port, s in c["input_ports"].items()},
                output_slots={slot: known[s] for slot, s in c["output_slots"].items()},
                config_schema=known[c["config_schema"]] if c["config_schema"] else None,
            )
        except (ValueError, KeyError):
            continue                              # references an unknown/broken schema -> omit (invalid)
    _user_contract_cache[user_id] = cache          # fresh dict: drops deleted/now-broken contracts
    return cache


_contract_cache_version: dict[str, tuple] = {}


def user_contracts(db: Session, user_id: str) -> dict[str, NodeContract]:
    # Gate on BOTH collections. A schema edit rebuilds the schema models as new
    # objects, so contracts cached against the old ones are stale — and edge
    # validation is identity-based, so they'd wrongly fail to match. Bumping on
    # the schema version too forces a contract rebuild whenever schemas change.
    version = (contract_version(db, user_id=user_id), schema_version(db, user_id=user_id))
    if _contract_cache_version.get(user_id) == version and user_id in _user_contract_cache:
        return _user_contract_cache[user_id]
    defs = get_contract_dict(db, user_id=user_id)
    contracts = build_contracts(db, defs, user_id)
    _contract_cache_version[user_id] = version
    return contracts


def build_contract(contract_name, contract, schemas) -> NodeContract:
    # One-node-per-activity build: identity across nodes/ports is never compared at
    # runtime, so `built` is just a local memo to avoid rebuilding a schema that
    # several ports/slots (or nested fields) of THIS contract share.
    # single_build_helper dispatches each schema name: dev -> _schema_registry
    # (canonical), user -> build_schema.
    built: dict = {}
    input_ports = {
        port: single_build_helper(s, schemas, built)
        for port, s in contract["input_ports"].items()
    }
    output_slots = {
        slot: single_build_helper(s, schemas, built)
        for slot, s in contract["output_slots"].items()
    }
    cfg = contract["config_schema"]
    config_schema = single_build_helper(cfg, schemas, built) if cfg else None

    return NodeContract(
        input_ports=input_ports,
        output_slots=output_slots,
        config_schema=config_schema,
    )
