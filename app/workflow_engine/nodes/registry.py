# regsitry is used to handle the different nodes types in different part of the 

from ..dev.nodes.base import BaseNode

_registry: dict[str, type[BaseNode]] = {}
_type_registry: dict[str, type[BaseNode]] = {}

'''
Decorator @register_node(type_name= "node name")
register a new node type to be used in the app, not a new node instance !!!!
'''
def register_node(type_name: str):
    def decorator(cls: type[BaseNode]) -> type[BaseNode]:
        _registry[type_name] = cls
        return cls                    # return the class unchanged
    return decorator

# finds an existing node by name -> might chnage to uuid4

def resolve(type_name: str) -> type[BaseNode]:
    if type_name in _registry:
        return _registry[type_name]
    # Subgraph nodes use the convention "base_subgraph.{subgraph_id}" so each saved
    # subgraph is a distinct catalog type for the frontend. They all resolve to the
    # class registered under the prefix (the specific subgraph rides in
    # config["subgraph_id"]). Exact matches above always win, so ordinary node types
    # — which never contain a "." — are unaffected.
    base = type_name.split(".", 1)[0]
    if base in _registry:
        return _registry[base]
    raise KeyError(f"No node type registered: {type_name}")


# all registered (type_name -> class) pairs, in registration order.
# Used by the catalog builder to expose the full node palette to the frontend.
def all_nodes() -> dict[str, type[BaseNode]]:
    return dict(_registry)

def developer_nodes_dict() -> dict[str, dict]:
    """Developer-registered schemas as leaf entries for SchemaBuilder: names must
    be present so user schemas can reference them, but they're trusted built-ins
    with no user fields to traverse, so each maps to an empty field dict."""
    return {name: {} for name in _registry}


'''
Decorator @register_type(type_name= "base node name")
register a new base node type to be used by the user to create a new custom node class
'''
def register_type(type_name: str):
    def decorator(cls: type[BaseNode]) -> type[BaseNode]:
        _type_registry[type_name] = cls
        return cls                    # return the class unchanged
    return decorator

def resolve_type(type_name: str) -> type[BaseNode]:
    if type_name in _type_registry:
        return _type_registry[type_name]
    base = type_name.split(".", 1)[0]
    if base in _type_registry:
        return _type_registry[base]
    raise KeyError(f"No base node type registered: {type_name}")