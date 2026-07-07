"""Runtime resolver for `kind="db"` bindings.

Turns a `ResourceRef` (which carries only a credential-row `id`) into a live, pooled
SQLAlchemy `Engine` for the user's target database. This is the ONE place the
decrypted password and the `Dialect`-derived driver meet — everything upstream
(GraphDef, Temporal event history) carries only the `id`.

Threading model: the engine is **synchronous** (psycopg2 / pymysql / pyodbc). DB
nodes are written as plain `def execute`, so `node_runner` already runs them in a
thread — the blocking connect/query never touches the worker's event loop. There is
deliberately **no** `asyncio.to_thread` in here: a resolver called from a threaded
sync node has no running loop to offload onto, and wrapping would be redundant. (An
*async* node that needs a DB should wrap the call itself:
`await asyncio.to_thread(lambda: engine.connect()...)`.)

Heavy imports (the sqlalchemy engine machinery, the app DB session, the secret
getter) are lazy so importing this module — which happens transitively inside the
Temporal workflow sandbox via `nodes/base.py` — never builds the app engine.
"""
import threading

from sqlalchemy.orm import Session

from .registry import binding_kind, binding_exists_check
from ..core.binding import ResourceRef

# NOTE: `app.db.*` is imported LAZILY inside the functions below, never at module
# top. Importing any `app.db` submodule runs `app/db/__init__.py`, which imports
# `session` and builds the app engine + constructs Settings. This module is imported
# for registration inside the Temporal workflow sandbox (via nodes/base.py →
# bindings/__init__.py), so keeping the top light avoids dragging the app DB engine
# and full config into that import path.


# conn_id -> Engine (a connection pool). Cached like get_object_store(), but keyed
# per target DB and lock-guarded: an Engine owns a pool, so a double-build under a
# race would leak connections (worse than object_store's benign single-client race).
_engines: dict[str, object] = {}
_lock = threading.Lock()

def get_engine(conn_id: str, user_id: str):
    """Return the cached pooled `Engine` for a user's DB connection, building it once
    on first use. Safe to share across concurrent node activities — each `.connect()`
    checks out its own connection from the pool."""
    engine = _engines.get(conn_id)
    if engine is not None:
        return engine
    with _lock:
        engine = _engines.get(conn_id)          # re-check inside the lock (double-checked)
        if engine is None:
            engine = _build_engine(conn_id, user_id)
            _engines[conn_id] = engine
        return engine


def _build_engine(conn_id: str, user_id: str):
    # Lazy imports (see module note): pull the sqlalchemy engine machinery + app DB
    # only when we actually build an engine, not at import/registration time.
    from sqlalchemy import create_engine, URL
    from app.db.session import SessionLocal
    from app.db.repositories.resources.db_connections import get_db_conn, get_connection_secret

    # Read the credential row + decrypt the secret in one short-lived app-DB session.
    with SessionLocal() as db:
        row = get_db_conn(db, id=conn_id, user_id=user_id)
        if row is None:
            # Owned-by-user check is implicit (the query is user-scoped). The builder
            # validates existence up front, so this only fires if the row was deleted
            # between build and run.
            raise KeyError(f"db connection '{conn_id}' not found for this user")
        password = get_connection_secret(db, id=conn_id, user_id=user_id)

    url = URL.create(
        row.dialect_driver,                 # e.g. "postgresql+psycopg2" — a SYNC driver
        username=row.username,
        password=password,                  # decrypted; lives only in memory, only here
        host=row.host,
        port=row.port,                      # None -> driver default
        database=row.database,
        query=row.options or {},            # SSL/schema/timeout knobs, if any
    )
    # pool_pre_ping drops stale connections (the pool may outlive a DB restart); the
    # default QueuePool bounds concurrent connections per target DB.
    return create_engine(url, pool_pre_ping=True)


@binding_kind("db")
def resolve_db(ref: ResourceRef, user_id: str):
    """ResourceRef -> live pooled `Engine`. Registered under kind="db"; a node reaches
    it through `BaseNode.get_db(alias)` (which passes the node's own `user_id`)."""
    return get_engine(ref.id, user_id)


@binding_exists_check("db")
def db_ref_exists(ref: ResourceRef, user_id: str, db: Session) -> bool:
    # Cheap build-time check: just confirm the credential row exists for this user.
    # Does NOT open a connection to the target DB (that's the resolver's job at run
    # time). Reuses the store's user-scoped getter. Called from the builder (API
    # process) with a live session, so the lazy import here is already warm.
    from app.db.repositories.resources.db_connections import get_db_conn
    return get_db_conn(db, id=ref.id, user_id=user_id) is not None
