from ..dev.nodes.base import BaseNode
from ..contracts.materialize import user_contracts
from ..contracts.registry import contract_registry as dev_contracts
from sqlalchemy.orm import Session
from app.db.repositories.user_nodes import get_nodes_dict, collection_node_version as node_version
from app.db.repositories.contracts import collection_contract_version as contract_version
from app.db.repositories.schemas import collection_schema_version as schema_version
from .registry import resolve_type
from .registry import registry
from ..contracts.materialize import build_contract
from .registry import resolve

user_node_cache: dict[str, dict[str, type[BaseNode]]] = {}  # {user_id: {name: node class}}
node_cache_version: dict[str, tuple] = {}


def build_nodes(db: Session, defs: dict[str, dict], user_id) -> dict[str, type[BaseNode]]:
    user_schema = user_contracts(db, user_id)            # user's built contracts (also populates their cache)
    known = {**dev_contracts, **user_schema}        # name -> model; names are unique across dev/user
    cache: dict[str, type[BaseNode]] = {}
    for name, c in defs.items():
        type_ = c["type"]
        contract = c["contract"]
        try:
            # Only set what the user provided; the rest (binding_kinds, config_labels,
            # execute, check_structure…) inherits from the base type.
            ns = {"contract": known[contract]}
            if c.get("label"):          ns["label"] = c["label"]
            if c.get("description"):    ns["description"] = c["description"]
            if c.get("config_labels"):  ns["config_labels"] = c["config_labels"]
            if c.get("binding_kinds"):  ns["binding_kinds"] = c["binding_kinds"]
            if c.get("supported_formats"): ns["supported_formats"] = c["supported_formats"]
            if c.get("emitted_formats"):   ns["emitted_formats"] = c["emitted_formats"]
            if c.get("dev"):            ns["dev"] = True   # run user code un-sandboxed

            node_cls = type(name, (resolve_type(type_),), ns)
        except (ValueError, KeyError):
            continue                              # references an unknown/broken contract -> omit (invalid)
        # A node whose contract builds can still be structurally invalid for its base
        # type (e.g. a sink that declares output slots). Omit those too, so user_nodes
        # is genuinely "valid only": the catalog flags them (valid=False, port-less) and
        # the graph builder can't resolve them into a graph.
        if node_cls.check_structure(known[contract], node_cls.binding_kinds):
            continue
        cache[name] = node_cls
    user_node_cache[user_id] = cache          # fresh dict: drops deleted/now-broken nodes
    return cache

def user_nodes(db: Session, user_id: str) -> dict[str, type[BaseNode]]:
    # Gate on BOTH collections. A schema edit rebuilds the schema models as new
    # objects, so nodes cached against the old ones are stale — and edge
    # validation is identity-based, so they'd wrongly fail to match. Bumping on
    # the schema version too forces a node rebuild whenever schemas change.
    version = (
        node_version(db, user_id=user_id),
        contract_version(db, user_id=user_id),
        schema_version(db, user_id=user_id),
    )
    if node_cache_version.get(user_id) == version and user_id in user_node_cache:
        return user_node_cache[user_id]
    defs = get_nodes_dict(db, user_id=user_id)
    nodes = build_nodes(db, defs, user_id)
    node_cache_version[user_id] = version
    return nodes

def build_nodes_dict(db: Session, user_id) -> dict[str, type[BaseNode]]:
    # Frozen per-build node catalog: dev registry + the user's materialized nodes.
    # Names are unique across dev/user (enforced at create), so neither shadows.
    return registry | user_nodes(db, user_id)


def build_node(name:str, node_dict: dict, contract_def: dict | None, schemas) -> type[BaseNode]:

    type_ = node_dict["type"]
    contract_name = node_dict["contract"]

    # A user node may reference a dev contract by name: reuse the canonical one,
    # don't rebuild it (contract_def is None in that case).
    if contract_name in dev_contracts:
        contract_obj = dev_contracts[contract_name]
    else:
        contract_obj = build_contract(contract_name, contract_def, schemas)

    # Only the contract is user-supplied; the rest (binding_kinds, config_labels,
    # execute, check_structure…) inherits from the base type.
    ns = {"contract": contract_obj}
    if node_dict.get("binding_kinds"):
        ns["binding_kinds"] = node_dict["binding_kinds"]
    if node_dict.get("supported_formats"):
        ns["supported_formats"] = node_dict["supported_formats"]
    if node_dict.get("emitted_formats"):
        ns["emitted_formats"] = node_dict["emitted_formats"]
    if node_dict.get("dev"):
        ns["dev"] = True   # run user code un-sandboxed (in-process)
    return type(name, (resolve_type(type_),), ns)
   
class UnknownNodeTypeError(Exception):
    ...

def resolve_user_node(type_name: str, user_nodes_dict: dict):
    if type_name in user_nodes_dict:
        return  user_nodes_dict[type_name]         # user-defined node type
    try:
        return resolve(type_name)   # dev node / base_subgraph.{id}
    except KeyError:
        raise UnknownNodeTypeError(type_name)
    