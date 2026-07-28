from app.db.repositories import graphs as graphs_repo
from app.db.repositories import workflow_runs as runs_repo
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef

USER = "user_dev_001"
OTHER_USER = "user_other"


def _graph_def():
    return GraphDef(
        nodes={
            "t1":   NodeDef(id="t1",   type="v1_trigger_1"),
            "sink": NodeDef(id="sink", type="v1_sink"),
        },
        edges=[EdgeDef(from_node_id="t1", from_slot="default", to_node_id="sink", to_port="default")],
        resources={},
    )


# ── graph repository ────────────────────────────────────────────────

def test_save_and_get_graph(db):
    row, _ = graphs_repo.save_graph(db, user_id=USER, name="my graph", graph_def=_graph_def())
    assert row.id is not None
    fetched = graphs_repo.get_graph(db, user_id=USER, graph_id=row.id)
    assert fetched.name == "my graph"
    assert fetched.user_id == USER


def test_get_graph_wrong_user(db):
    row, _ = graphs_repo.save_graph(db, user_id=USER, name="g", graph_def=_graph_def())
    assert graphs_repo.get_graph(db, user_id=OTHER_USER, graph_id=row.id) is None


def test_get_graph_not_found(db):
    assert graphs_repo.get_graph(db, user_id=USER, graph_id="nonexistent") is None


def test_list_graphs(db):
    graphs_repo.save_graph(db, user_id=USER, name="a", graph_def=_graph_def())
    graphs_repo.save_graph(db, user_id=USER, name="b", graph_def=_graph_def())
    graphs_repo.save_graph(db, user_id=OTHER_USER, name="c", graph_def=_graph_def())
    rows = graphs_repo.list_graphs(db, user_id=USER)
    assert len(rows) == 2
    assert all(r.user_id == USER for r in rows)


def test_update_graph(db):
    row, _ = graphs_repo.save_graph(db, user_id=USER, name="old", graph_def=_graph_def())
    updated = graphs_repo.update_graph(db, user_id=USER, graph_id=row.id, name="new", graph_def=_graph_def())
    assert updated.name == "new"


def test_update_graph_not_found(db):
    assert graphs_repo.update_graph(db, user_id=USER, graph_id="bad-id", name="x", graph_def=_graph_def()) is None


def test_delete_graph(db):
    row, _ = graphs_repo.save_graph(db, user_id=USER, name="g", graph_def=_graph_def())
    assert graphs_repo.delete_graph(db, user_id=USER, graph_id=row.id) is True
    assert graphs_repo.get_graph(db, user_id=USER, graph_id=row.id) is None


def test_delete_graph_not_found(db):
    assert graphs_repo.delete_graph(db, user_id=USER, graph_id="nonexistent") is False


def test_nodes_serialised_as_dict(db):
    row, _ = graphs_repo.save_graph(db, user_id=USER, name="g", graph_def=_graph_def())
    assert isinstance(row.nodes, dict)
    assert "t1" in row.nodes


# ── workflow_runs repository ────────────────────────────────────────

def test_save_and_get_run(db):
    run = runs_repo.save_run(db, workflow_id="wf-1", user_id=USER, graph_id="g-1")
    assert run.workflow_id == "wf-1"
    fetched = runs_repo.get_run(db, user_id=USER, workflow_id="wf-1")
    assert fetched.graph_id == "g-1"


def test_get_run_wrong_user(db):
    runs_repo.save_run(db, workflow_id="wf-2", user_id=USER, graph_id="g-1")
    assert runs_repo.get_run(db, user_id=OTHER_USER, workflow_id="wf-2") is None


def test_get_run_not_found(db):
    assert runs_repo.get_run(db, user_id=USER, workflow_id="nonexistent") is None


def test_list_runs_for_graph(db):
    runs_repo.save_run(db, workflow_id="wf-a", user_id=USER, graph_id="g-1")
    runs_repo.save_run(db, workflow_id="wf-b", user_id=USER, graph_id="g-1")
    runs_repo.save_run(db, workflow_id="wf-c", user_id=USER, graph_id="g-2")
    rows = runs_repo.list_runs_for_graph(db, user_id=USER, graph_id="g-1")
    assert len(rows) == 2


def test_delete_run(db):
    runs_repo.save_run(db, workflow_id="wf-del", user_id=USER, graph_id="g-1")
    assert runs_repo.delete_run(db, user_id=USER, workflow_id="wf-del") is True
    assert runs_repo.get_run(db, user_id=USER, workflow_id="wf-del") is None


def test_delete_run_not_found(db):
    assert runs_repo.delete_run(db, user_id=USER, workflow_id="nonexistent") is False
