from sqlalchemy.orm import Session
from pydantic import BaseModel, create_model
from app.db.repositories.schemas import get_schemas_dict, collection_schema_version
from ..builders.schema_builder import SchemaBuilder
from .registry import developer_schema_dict, _schema_registry, SCALARS, CONTAINERS
from typing import Any

_schema_basemodel_cache: dict[str, dict[str, type[BaseModel]]] = {}
    # dict[user_id, dict[name, BaseModel]]

def build_models(defs: dict[str, dict], user_id) -> dict[str, type[BaseModel]]:

    _schema_basemodel_cache[user_id] = {}

    # defs is [name, BaseModel], eg Intboc: {"value": "int"}
    b = SchemaBuilder(defs | developer_schema_dict())
    
    schemas_to_initialize, _ = b.get_correct_schemas()
    
    for schema_name in schemas_to_initialize:
        if schema_name not in defs: # schema is in the dev _schema_registry
            continue
        base_model_dict = {}
        
        for field, type_str in defs[schema_name].items():
            base_model_dict[field] = (resolve_schema(type_str, user_id=user_id), ...)
        SchemaModel = create_model(schema_name, **base_model_dict)
        _schema_basemodel_cache[user_id][schema_name] = SchemaModel
    
    return _schema_basemodel_cache[user_id]


_schema_cache_version: dict[str, tuple] = {}

def user_models(db: Session, user_id: str) -> dict[str, type[BaseModel]]:
    version = collection_schema_version(db, user_id=user_id)
    if _schema_cache_version.get(user_id) == version and user_id in _schema_basemodel_cache:
        return _schema_basemodel_cache[user_id]
    defs = get_schemas_dict(db, user_id=user_id)
    models = build_models(defs, user_id)
    _schema_cache_version[user_id] = version
    return models


# models will reference the 
def resolve_schema(spec, user_id) -> type[Any]:
    # leaf: a bare string — scalar keyword or a model name
    if isinstance(spec, str):
        if spec in SCALARS:
            return SCALARS[spec]
        if spec in _schema_registry:            # models from dev registry
            return _schema_registry[spec]
        if spec in _schema_basemodel_cache[user_id]:     # user models already built in topo order to ensure correct versions 
            return _schema_basemodel_cache[user_id][spec]
        
        raise ValueError(f"unknown type '{spec}'")
    # container: {"container": "Collection", "arg": <spec>}
    container = CONTAINERS[spec["container"]]

    if spec["container"] == "Collection" and isinstance(spec["arg"], str) and spec["arg"] in SCALARS:
        raise ValueError(f"Collection cannot wrap scalar '{spec['arg']}': its 'arg' must be a schema name")
    return container[resolve_schema(spec["arg"], user_id=user_id)]


# recursive single schema build. `built` memoizes name -> model across the whole
# frozen build so every reference to a schema shares one object (edge validation
# is identity-based). Dev schemas come from _schema_registry and are already canonical.
def single_build_helper(spec, schemas_defs, built) -> type[Any]:
    if isinstance(spec, str):
        if spec in SCALARS:
            return SCALARS[spec]
        if spec in _schema_registry:            # dev models: canonical, never rebuild
            return _schema_registry[spec]
        if spec in schemas_defs:                # user model: build (memoized) on demand
            return build_schema(spec, schemas_defs, built)

        raise ValueError(f"unknown type '{spec}'")
    # container: {"container": "Collection", "arg": <spec>}
    container = CONTAINERS[spec["container"]]
    # Collection wraps schema rows, not primitives — Collection[int] is meaningless
    # (list[int] is fine, so this guard is Collection-only).
    if spec["container"] == "Collection" and isinstance(spec["arg"], str) and spec["arg"] in SCALARS:
        raise ValueError(f"Collection cannot wrap scalar '{spec['arg']}': its 'arg' must be a schema name")
    return container[single_build_helper(spec["arg"], schemas_defs, built)]

def build_schema(schema_name, schemas, built) -> type[BaseModel]:
    if schema_name in built:                    # memo: one object per name across the build
        return built[schema_name]
    base_model_dict = {}
    for field, type_str in schemas[schema_name].items():
        base_model_dict[field] = (single_build_helper(type_str, schemas, built), ...)

    model = create_model(schema_name, **base_model_dict)
    built[schema_name] = model
    return model
