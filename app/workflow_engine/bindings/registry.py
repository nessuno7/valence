from typing import Callable

from ..core.binding import ResourceRef

# kind -> resolver: turns a ResourceRef into a live client (runtime, in the activity).
_resolvers: dict[str, Callable] = {}
# kind -> existence check: does the referenced credential row exist for this user
# (build/validate time). Each kind knows its own credential table — the registry
# does not, so adding a kind never edits this file.
_checkers: dict[str, Callable] = {}

def binding_kind(kind: str):
    def decorator(fn):
        _resolvers[kind] = fn
        return fn
    return decorator

def binding_exists_check(kind: str):
    def decorator(fn):
        _checkers[kind] = fn
        return fn
    return decorator

def resolve_binding(kind: str) -> Callable:
    if kind not in _resolvers:
        raise KeyError(f"No binding kind registered: {kind}")
    return _resolvers[kind]

def ref_exists(ref: ResourceRef, user_id: str, db) -> bool:
    """True if `ref` points at a credential row owned by `user_id`. Dispatches to
    the kind's registered checker (which knows its own table). Raises KeyError if
    the kind is unknown — a graph referencing an unregistered kind is invalid."""
    if ref.kind not in _checkers:
        raise KeyError(f"No existence check registered for binding kind: {ref.kind}")
    return _checkers[ref.kind](ref, user_id, db)
