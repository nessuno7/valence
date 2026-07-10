from app.db.session import SessionLocal
from pydantic import BaseModel, create_model
from app.db.repositories.schemas import get_schemas_dict, collection_schema_version
from ...builders.schema_builder import SchemaBuilder
from .registry import developer_schema_dict, _schema_registry, SCALARS, CONTAINERS
from typing import Any

_schema_basemodel_cache: dict[str, dict[str, type[BaseModel]]] = {}
    # dict[user_id, dict[name, BaseModel]]

def build_models(defs: dict[str, dict], user_id) -> dict[str, type[BaseModel]]:

    if user_id not in _schema_basemodel_cache:
        _schema_basemodel_cache[user_id] = {}

    # defs is [name, BaseModel], eg Intboc: {"value": "int"}
    b = SchemaBuilder(defs | developer_schema_dict())
    
    schemas_to_initialize, broken_schemas = b.get_correct_schemas()
    for schema_name in broken_schemas:
        if schema_name in _schema_basemodel_cache[user_id]:
            del _schema_basemodel_cache[user_id][schema_name]
    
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

def user_models(user_id: str) -> dict[str, type[BaseModel]]:
    with SessionLocal() as db:
        version = collection_schema_version(db, user_id=user_id)
        if _schema_cache_version.get(user_id) == version and user_id in _schema_basemodel_cache:
            return _schema_basemodel_cache[user_id]
        defs = get_schemas_dict(db, user_id=user_id)
    models = build_models(defs, user_id)
    _schema_cache_version[user_id] = version
    return models


# models will reference the 
def resolve_schema(spec, user_id = None) -> type[Any]:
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
    return container[resolve_schema(spec["arg"], user_id=user_id)]
