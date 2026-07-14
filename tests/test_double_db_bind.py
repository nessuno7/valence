"""Covers the `double-db-bind` graph (saved in the app DB under that name): a single
`processor_db_query` node bound to TWO separate db connections, one query per port.

Saved graph shape:
    v1_string_trigger("sprocket") ─► processor_db_query.sales     ─► v1_int_sink
    v1_string_trigger("nuts")     ─► processor_db_query.inventory ─► v1_int_sink

  bindings: sales → a postgres connection, inventory → a mysql connection.

Two tests:
  1. Rebuild that exact GraphDef (same node ids, config, edges, two db bindings) and
     assert it validates — proves the string-trigger → db-processor → int-sink wiring
     with two db bindings is a legal graph (exercises the SingleString/IntBox shared
     contracts the edges rely on).
  2. Attach two identical in-memory DBs to the two bindings and run the SAME query
     against each, asserting both output slots return the same value — the core check
     that binding two DBs to one node routes each independently yet consistently.

Like tests/test_db_node.py we monkeypatch `db_binding.get_engine` so the node resolves
its bindings to our populated engines and never touches the credential store or app DB.
"""
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.workflow_engine.bindings import db as db_binding
from app.workflow_engine.builders.graphs.workflow_builder import GraphBuilder, Err
from app.workflow_engine.nodes.registry import _registry
from app.workflow_engine.core.binding import ResourceRef
from app.workflow_engine.nodes.registry import resolve
from tests.helpers import no_subgraph_lookup, all_refs_valid

USER = "user_dev_001"

# The two credential-row ids the saved graph binds to (postgres / mysql). Used only
# as opaque keys here — the monkeypatched resolver maps each to an in-memory engine.
SALES_ID = "23d32972-30dd-4e21-b786-5df4c05e9344"
INV_ID = "c701c4e4-13ed-4179-a2d7-dddc9835d05e"


def _db_bindings() -> dict[str, ResourceRef]:
    return {
        "sales": ResourceRef(kind="db", alias="sales", id=SALES_ID),
        "inventory": ResourceRef(kind="db", alias="inventory", id=INV_ID),
    }


def test_double_db_bind_graph_validates():
    """Reconstruct the saved graph (exact node ids / config / edges / bindings) and
    assert the builder accepts it."""
    b = GraphBuilder(no_subgraph_lookup, all_refs_valid, _registry)
    (
        b.add_node("trigger_2_l19u", "v1_string_trigger", config={"sentence": "sprocket"})
        .add_node("trigger_3_c0ck", "v1_string_trigger", config={"sentence": "nuts"})
        .add_node(
            "db_1_wb5b",
            "processor_db_query",
            config={
                "sales": "SELECT SUM(amount) FROM sales WHERE product = :sentence",
                "inventory": "SELECT SUM(quantity) FROM inventory WHERE item = :sentence",
            },
        )
        .add_node("sink_1_muh6", "v1_int_sink")
        .add_node("sink_2_ydpk", "v1_int_sink")
        .add_edge("trigger_2_l19u", "default", "db_1_wb5b", "sales")
        .add_edge("trigger_3_c0ck", "default", "db_1_wb5b", "inventory")
        .add_edge("db_1_wb5b", "sales", "sink_1_muh6", "default")
        .add_edge("db_1_wb5b", "inventory", "sink_2_ydpk", "default")
    )
    # add_node doesn't take bindings — attach them to the db node's NodeDef directly.
    b._nodes["db_1_wb5b"].bindings = _db_bindings()

    result = b.validate_with_errors()
    assert not isinstance(result, Err), result.errors


# ── the core check: same query on each bound DB → same output ────────────────────

def _seed_engine(rows: list[dict]):
    """An in-memory SQLite DB with a `metric(name, val)` table. StaticPool + one
    connection keeps every query on the same in-memory DB (same trick as conftest)."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE metric (name TEXT, val INTEGER)"))
        conn.execute(text("INSERT INTO metric (name, val) VALUES (:name, :val)"), rows)
    return engine


def test_same_query_on_each_db_gives_same_output(monkeypatch):
    # Two DISTINCT engines behind the two bindings, seeded with IDENTICAL data — so
    # the same query must return the same answer from each.
    data = [
        {"name": "widget", "val": 3},
        {"name": "widget", "val": 7},
        {"name": "gadget", "val": 5},
    ]
    engines = {SALES_ID: _seed_engine(data), INV_ID: _seed_engine(data)}
    assert engines[SALES_ID] is not engines[INV_ID]           # genuinely two DBs
    monkeypatch.setattr(db_binding, "get_engine", lambda conn_id, user_id: engines[conn_id])

    node = resolve("processor_db_query")()
    node._user_id = USER
    node._bindings = _db_bindings()

    # The SAME query on both ports (the graph normally runs a different query per port;
    # here we deliberately share one to test cross-DB consistency).
    query = "SELECT SUM(val) FROM metric WHERE name = :sentence"
    out = node.execute(
        inputs={"sales": {"sentence": "widget"}, "inventory": {"sentence": "widget"}},
        configs={"sales": query, "inventory": query},
    )

    # Ground truth: 3 + 7 = 10 for "widget".
    with engines[SALES_ID].connect() as conn:
        expected = conn.execute(text(query), {"sentence": "widget"}).scalar()
    assert expected == 10

    # Each binding produced the ground-truth value, and the two slots agree.
    assert out["sales"] == {"value": expected}
    assert out["inventory"] == {"value": expected}
    assert out["sales"] == out["inventory"]
