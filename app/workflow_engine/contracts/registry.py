from app.workflow_engine.core.contract import NodeContract

# this contract registry is only for dev node contracts
_contract_registry: dict[str, NodeContract] = {}

'''
register_contract(name, contract) registers a developer NodeContract by name.

Mirrors schemas/registry.py, but NodeContracts are *instances* (not classes), so
this is a plain function call rather than a class decorator. Call it at the
declaration site and keep the module global:

    v1_gate_cntr = register_contract("v1_gate_cntr", NodeContract(...))
'''
def register_contract(name: str, contract: NodeContract) -> NodeContract:
    _contract_registry[name] = contract
    return contract               # returned so the module global stays bound


# all registered (name -> contract) pairs, in registration order.
# Used by the catalog builder to expose the full dev-contract palette to the frontend.
def all_contracts() -> dict[str, NodeContract]:
    return dict(_contract_registry)


def developer_contracts_dict() -> dict[str, NodeContract]:
    """Developer-registered contracts, keyed by name. The /contracts router uses
    the keys to reject user contract names that collide with a built-in one."""
    return dict(_contract_registry)
