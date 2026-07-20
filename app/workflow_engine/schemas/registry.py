from pydantic import BaseModel

# this schema registry is only for dev nodes
_schema_registry: dict[str, type[BaseModel]] = {}

'''
Decorator @register_schema(type_name= "schema name")
register a new node type to be used in the app, not a new node instance !!!!
'''
def register_schema(type_name: str):
    def decorator(cls: type[BaseModel]) -> type[BaseModel]:
        _schema_registry[type_name] = cls
        return cls                    # return the class unchanged
    return decorator


# all registered (type_name -> class) pairs, in registration order.
# Used by the catalog builder to expose the full node palette to the frontend.
def all_schemas() -> dict[str, type[BaseModel]]:
    return dict(_schema_registry)


def developer_schema_dict() -> dict[str, dict]:
    """Developer-registered schemas as leaf entries for SchemaBuilder: names must
    be present so user schemas can reference them, but they're trusted built-ins
    with no user fields to traverse, so each maps to an empty field dict."""
    return {name: {} for name in _schema_registry}


SCALARS = {"int": int, "str": str, "float": float, "bool": bool}
CONTAINERS = {"list": list}   # "Collection" is added by dev/map_schema.py after the class is defined (avoids a circular import)







    