"""End-to-end check of the `demo_db_query` DB node against a real (in-memory)
target database.

Builds a SQLite DB with a `sales(name, sales)` table and 150 rows, runs a query
directly to get the ground-truth answer, then runs the SAME query through the
DB node (resolving its `db` binding to that same engine) and asserts the node's
output matches the direct query.

The node reaches its engine via `self.get_resources("sales")` -> resolve_db ->
`db_binding.get_engine(conn_id, user_id)`. We monkeypatch that one call to return
our populated engine, so the test never touches the credential store or the app
DB — it isolates "does the node query correctly and report the right answer".
"""
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.workflow_engine.bindings import db as db_binding
from app.workflow_engine.core.binding import ResourceRef
from app.workflow_engine.nodes.catalog.registry import resolve

USER = "user_dev_001"


def _make_sales_engine():
    """A real in-memory SQLite DB standing in for the user's target database.
    StaticPool + one connection keeps the schema and every query on the SAME
    in-memory DB (same trick conftest uses for the app test DB)."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE sales (name TEXT, sales INTEGER)"))
        conn.execute(
            text("INSERT INTO sales (name, sales) VALUES (:name, :sales)"),
            [{"name": f"cust-{i}", "sales": i} for i in range(150)],   # >100 rows
        )
    return engine


def test_db_node_matches_direct_query(monkeypatch):
    engine = _make_sales_engine()

    # Point the db resolver at our populated engine (bypasses the credential store).
    monkeypatch.setattr(db_binding, "get_engine", lambda conn_id, user_id: engine)

    # ORDER BY makes the "first row" preview deterministic across the two runs.
    query = "SELECT name, sales FROM sales WHERE sales >= 100 ORDER BY sales"

    # 1) Ground truth: run the query directly against the DB.
    with engine.connect() as conn:
        rows = conn.execute(text(query)).fetchall()
    preview = str(tuple(rows[0])) if rows else "(no rows)"
    expected = {"default": {"number": len(rows), "name": f"{len(rows)} row(s); first={preview}"}}

    # sanity: sales 100..149 inclusive → 50 rows, so the node is really querying data
    assert len(rows) == 50

    # 2) Same query, run through the DB node.
    node = resolve("trigger_db_query")()
    node._user_id = USER
    node._bindings = {"sales": ResourceRef(kind="db", alias="sales", id="test-conn")}

    got = node.execute(inputs={}, configs={"query": query})

    # 3) The node's answer matches the direct query, byte for byte.
    assert got == expected
