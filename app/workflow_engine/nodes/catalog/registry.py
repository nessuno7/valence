# regsitry is used to handle the different nodes types in different part of the 

from ..base import BaseNode

_registry: dict[str, type[BaseNode]] = {}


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