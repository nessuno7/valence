# Import the resolver modules for their @binding_kind / @binding_exists_check side
# effects — importing them is what registers each kind into the registry. Anything
# that touches this package (e.g. nodes/base.py doing `from ..bindings.registry
# import resolve_binding`) imports this __init__ first, so registration is automatic.
# Same "import for side effects" pattern the node catalog uses.
from . import db, llm, cloud_store, http_auth  # noqa: F401
