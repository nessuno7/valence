"""
Subgraph coverage — every layer a subgraph touches, all deterministic (no live
Temporal needed):

  1. SubgraphBuilder        — boundary detection, internal mapping, validation
  2. nested subgraphs       — recursion, cycle / not-found via the lookup func
  3. GraphBuilder           — a graph that embeds a subgraph node
  4. subgraphs repository   — CRUD + JSON-safe mapping round-trip (set→list→set)
  5. /subgraphs API         — CRUD, validation surfacing, self-reference cycle
  6. dynamic catalog        — valid/invalid flag for the palette

Node contracts used (see schemas/common_contracts.py):
  v1_trigger_1  out default: TriggerOutput          (no inputs)
  v1_proc_1     in/out default: TriggerOutput
  v1_proc_2     in/out default: IntListData
  v1_gate       in default: TriggerOutput; out geq/les; config IntGateCondition
  v1_sink       in default: TriggerOutput           (no outputs)
"""
import pytest

from app.workflow_engine.builders.subgraph_builder import SubgraphBuilder, Ok, Err
from app.workflow_engine.builders.workflow_builder import GraphBuilder
from app.workflow_engine.core.subgraph_def import (
    SubgraphDef,
    InternalMapping,
    OutputKey,
    SubgraphCycleError,
    SubgraphNotFoundError,
)
from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.db.repositories import subgraphs as subgraphs_repo
from tests.helpers import no_subgraph_lookup

USER = "user_dev_001"      # == MOCK_USER_ID, what the API + catalog read
OTHER_USER = "user_other"


def _errs(result) -> list[str]:
    """Pull the error list out of a builder result regardless of Ok/Err."""
    return result.errors if isinstance(result, Err) else []


def _has(result, keyword: str) -> bool:
    return any(keyword in e for e in _errs(result))


# ─────────────────────────────────────────────────────────────────────────────
# 1. SubgraphBuilder — boundary detection & validation
# ─────────────────────────────────────────────────────────────────────────────

def test_unconnected_ports_become_external_boundary():
    # A lone processor is a VALID subgraph: its unconnected port/slot are exposed
    # as the subgraph's external boundary (this is the key difference from a graph,
    # which would reject the same shape as "unconnected").
    res = SubgraphBuilder("sg", no_subgraph_lookup).add_node("p1", "v1_proc_1").validate_with_errors()
    assert isinstance(res, Ok), _errs(res)
    assert "p1.default" in res.schema.external_input_ports
    assert "p1.default" in res.schema.external_output_slots


def test_internal_trigger_to_sink_has_no_boundary_and_terminal_output():
    # Fully self-contained: trigger drives a sink, nothing crosses the boundary.
    res = (
        SubgraphBuilder("sg", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "default", "sink", "default")
        .validate_with_errors()
    )
    assert isinstance(res, Ok), _errs(res)
    assert res.schema.external_input_ports == {}
    assert res.schema.external_output_slots == {}
    # sinks are recorded as terminal outputs (their payload goes to the UX terminal)
    assert res.mapping.terminal_outputs == {"sink"}


def test_schema_mismatch_on_internal_edge():
    res = (
        SubgraphBuilder("sg", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")     # outputs TriggerOutput
        .add_node("p2", "v1_proc_2")        # expects IntListData
        .add_edge("t1", "default", "p2", "default")
        .validate_with_errors()
    )
    assert isinstance(res, Err)
    assert _has(res, "schema mismatch")
    assert _has(res, "IntListData")


def test_invalid_input_port():
    res = (
        SubgraphBuilder("sg", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "wrong_port")
        .validate_with_errors()
    )
    assert isinstance(res, Err)
    assert _has(res, "wrong_port")


def test_invalid_output_slot():
    res = (
        SubgraphBuilder("sg", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "bad_slot", "sink", "default")
        .validate_with_errors()
    )
    assert isinstance(res, Err)
    assert _has(res, "bad_slot")


def test_config_invalid_inside_subgraph():
    # gate requires { condition }; empty config fails model_validate
    res = (
        SubgraphBuilder("sg", no_subgraph_lookup)
        .add_node("g1", "v1_gate", config={})
        .validate_with_errors()
    )
    assert isinstance(res, Err)
    assert _has(res, "config invalid")
    assert _has(res, "g1")


def test_empty_subgraph_has_no_start_or_output():
    # Nothing can start it and nothing leaves it → both boundary guards fire.
    res = SubgraphBuilder("sg", no_subgraph_lookup).validate_with_errors()
    assert isinstance(res, Err)
    assert _has(res, "no trigger or external start")
    assert _has(res, "no sink or external output")


# ─────────────────────────────────────────────────────────────────────────────
# 2. Nested subgraphs — recursion, cycle, not-found (via the lookup func)
# ─────────────────────────────────────────────────────────────────────────────

def _child_with_boundary() -> SubgraphDef:
    # proc_1 with nothing wired → external in/out "c.default"
    return SubgraphBuilder("child", no_subgraph_lookup).add_node("c", "v1_proc_1").build()


def test_nested_subgraph_exposes_child_ports():
    child = _child_with_boundary()
    lookup = lambda sid: child if sid == "child-id" else None
    res = (
        SubgraphBuilder("parent", lookup)
        .add_node("sg", "base_subgraph", config={"subgraph_id": "child-id"})
        .validate_with_errors()
    )
    assert isinstance(res, Ok), _errs(res)
    # the child's boundary is re-exported through the parent, prefixed by node id
    assert "sg.c.default" in res.schema.external_input_ports
    assert "sg.c.default" in res.schema.external_output_slots


def test_direct_self_reference_raises_cycle():
    # subgraph_id already on the ancestor path → cycle, raised before any lookup
    b = SubgraphBuilder("sg", lambda sid: None).add_node(
        "sg1", "base_subgraph", config={"subgraph_id": "X"}
    )
    with pytest.raises(SubgraphCycleError):
        b.validate_with_errors(_seen=("X",))


def test_missing_subgraph_raises_not_found():
    b = SubgraphBuilder("sg", lambda sid: None).add_node(
        "sg1", "base_subgraph", config={"subgraph_id": "missing"}
    )
    with pytest.raises(SubgraphNotFoundError):
        b.validate_with_errors()


# ─────────────────────────────────────────────────────────────────────────────
# 3. GraphBuilder embedding a subgraph node
# ─────────────────────────────────────────────────────────────────────────────

def test_graph_with_subgraph_node_is_valid():
    child = _child_with_boundary()
    lookup = lambda sid: child if sid == "child-id" else None
    g = (
        GraphBuilder("g", lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("sg", "base_subgraph", config={"subgraph_id": "child-id"})
        .add_node("sink", "v1_sink")
        .add_edge("t1", "default", "sg", "c.default")     # into the subgraph boundary
        .add_edge("sg", "c.default", "sink", "default")   # out of the subgraph boundary
    )
    assert g.validate_with_errors() == [], g.validate_with_errors()
    assert g.validate() is True


def test_graph_surfaces_subgraph_cycle_as_error():
    # child embeds a subgraph node pointing back at itself → cycle while resolving
    self_ref = SubgraphDef(
        nodes={"inner": NodeDef(id="inner", type="base_subgraph", config={"subgraph_id": "child-id"})},
        edges=[],
    )
    lookup = lambda sid: self_ref if sid == "child-id" else None
    g = GraphBuilder("g", lookup).add_node("sg", "base_subgraph", config={"subgraph_id": "child-id"})
    errors = g.validate_with_errors()
    assert any("Subgraph cycle" in e for e in errors), errors


def test_graph_surfaces_missing_subgraph_as_error():
    g = GraphBuilder("g", lambda sid: None).add_node(
        "sg", "base_subgraph", config={"subgraph_id": "gone"}
    )
    errors = g.validate_with_errors()
    assert any("is missing" in e for e in errors), errors


# ─────────────────────────────────────────────────────────────────────────────
# 4. subgraphs repository — CRUD + JSON-safe mapping round-trip
# ─────────────────────────────────────────────────────────────────────────────

def _sg_def(mapping: InternalMapping | None = None) -> SubgraphDef:
    return SubgraphDef(
        nodes={
            "t1": NodeDef(id="t1", type="v1_trigger_1"),
            "sink": NodeDef(id="sink", type="v1_sink"),
        },
        edges=[EdgeDef(from_node_id="t1", from_slot="default", to_node_id="sink", to_port="default")],
        mapping=mapping,
    )


def test_repo_save_and_get(db):
    row = subgraphs_repo.save_graph(db, user_id=USER, name="sg", graph_def=_sg_def())
    assert row.id is not None
    fetched = subgraphs_repo.get_graph(db, user_id=USER, graph_id=row.id)
    assert fetched.name == "sg"
    assert fetched.user_id == USER


def test_repo_get_wrong_user(db):
    row = subgraphs_repo.save_graph(db, user_id=USER, name="sg", graph_def=_sg_def())
    assert subgraphs_repo.get_graph(db, user_id=OTHER_USER, graph_id=row.id) is None


def test_repo_list_update_delete(db):
    a = subgraphs_repo.save_graph(db, user_id=USER, name="a", graph_def=_sg_def())
    subgraphs_repo.save_graph(db, user_id=USER, name="b", graph_def=_sg_def())
    assert len(subgraphs_repo.list_graphs(db, user_id=USER)) == 2

    updated = subgraphs_repo.update_graph(db, user_id=USER, graph_id=a.id, name="renamed", graph_def=_sg_def())
    assert updated.name == "renamed"

    assert subgraphs_repo.delete_graph(db, user_id=USER, graph_id=a.id) is True
    assert subgraphs_repo.get_graph(db, user_id=USER, graph_id=a.id) is None


def test_repo_get_subgraph_def_is_typed(db):
    row = subgraphs_repo.save_graph(db, user_id=USER, name="sg", graph_def=_sg_def())
    sd = subgraphs_repo.get_subgraph_def(db, USER, row.id)
    assert isinstance(sd, SubgraphDef)
    assert "t1" in sd.nodes


def test_mapping_with_set_is_json_safe_and_round_trips(db):
    # Regression: InternalMapping.terminal_outputs is a set[str]; the repo must
    # dump it JSON-safely (set→list) for the JSON column, and the typed fetch must
    # coerce it back to a set. Previously this raised "set is not JSON serializable".
    mapping = InternalMapping(
        terminal_outputs={"sink"},
        internal_output_mapping={"sink.default": OutputKey(node_id="sink", slot="default")},
    )
    row = subgraphs_repo.save_graph(db, user_id=USER, name="sg", graph_def=_sg_def(mapping))
    # stored as a JSON list, not a Python set
    assert isinstance(row.mapping["terminal_outputs"], list)
    assert row.mapping["terminal_outputs"] == ["sink"]
    # comes back out as a set
    sd = subgraphs_repo.get_subgraph_def(db, USER, row.id)
    assert sd.mapping.terminal_outputs == {"sink"}


# ─────────────────────────────────────────────────────────────────────────────
# 5. /subgraphs API
# ─────────────────────────────────────────────────────────────────────────────

SG_VALID = {
    "name": "sg valid",
    "nodes": {
        "t1": {"id": "t1", "type": "v1_trigger_1"},
        "sink": {"id": "sink", "type": "v1_sink"},
    },
    "edges": [
        {"from_node_id": "t1", "from_slot": "default", "to_node_id": "sink", "to_port": "default"}
    ],
}


def _create_sg(client, payload=SG_VALID) -> dict:
    r = client.post("/subgraphs/", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def test_api_create_valid_subgraph(client):
    body = _create_sg(client)
    assert body["valid"] is True
    assert body["validation_errors"] == []


def test_api_create_lone_processor_is_valid(client):
    # subgraph-specific: a single node with unconnected ports is valid (boundary)
    payload = {"name": "lone", "nodes": {"p1": {"id": "p1", "type": "v1_proc_1"}}, "edges": []}
    assert _create_sg(client, payload)["valid"] is True


def test_api_create_schema_mismatch_is_invalid_but_saved_and_listed(client):
    payload = {
        "name": "bad",
        "nodes": {
            "t1": {"id": "t1", "type": "v1_trigger_1"},
            "p2": {"id": "p2", "type": "v1_proc_2"},
        },
        "edges": [{"from_node_id": "t1", "from_slot": "default", "to_node_id": "p2", "to_port": "default"}],
    }
    body = _create_sg(client, payload)
    assert body["valid"] is False
    assert any("schema mismatch" in e for e in body["validation_errors"])
    # invalid subgraphs must still be saved and appear in the load list
    listed = client.get("/subgraphs/").json()
    assert any(x["id"] == body["id"] for x in listed)


def test_api_unknown_node_type_returns_422(client):
    r = client.post("/subgraphs/", json={"name": "x", "nodes": {"n": {"id": "n", "type": "nope"}}, "edges": []})
    assert r.status_code == 422
    assert "Unknown node type" in r.json()["detail"]


def test_api_crud_roundtrip(client):
    sid = _create_sg(client)["id"]

    got = client.get(f"/subgraphs/{sid}")
    assert got.status_code == 200
    assert got.json()["id"] == sid and "nodes" in got.json()

    upd = client.put(f"/subgraphs/{sid}", json={**SG_VALID, "name": "renamed"})
    assert upd.status_code == 200
    assert upd.json()["name"] == "renamed"

    assert client.delete(f"/subgraphs/{sid}").status_code == 204
    assert client.get(f"/subgraphs/{sid}").status_code == 404


def test_api_get_and_update_not_found(client):
    assert client.get("/subgraphs/does-not-exist").status_code == 404
    assert client.put("/subgraphs/does-not-exist", json=SG_VALID).status_code == 404


def test_api_self_reference_cycle_caught_on_first_update(client):
    # Wiring a subgraph node back to its OWN id must be flagged immediately (root_id
    # is seeded into the ancestor path), not only on the second save.
    sid = _create_sg(client)["id"]
    self_ref = {
        "name": "self",
        "nodes": {"sg": {"id": "sg", "type": "base_subgraph", "config": {"subgraph_id": sid}}},
        "edges": [],
    }
    r = client.put(f"/subgraphs/{sid}", json=self_ref)
    assert r.status_code == 200
    body = r.json()
    assert body["valid"] is False
    assert any("Subgraph cycle" in e for e in body["validation_errors"]), body["validation_errors"]


# ─────────────────────────────────────────────────────────────────────────────
# 6. Dynamic catalog (palette) — valid/invalid flag
# ─────────────────────────────────────────────────────────────────────────────

def test_dynamic_catalog_flags_valid_and_invalid(db, db_engine, monkeypatch):
    from sqlalchemy.orm import sessionmaker
    from app.workflow_engine.nodes import catalog

    # valid → mapping present; invalid → mapping None
    subgraphs_repo.save_graph(db, user_id=USER, name="ok", graph_def=_sg_def(InternalMapping(terminal_outputs={"sink"})))
    subgraphs_repo.save_graph(db, user_id=USER, name="broken", graph_def=_sg_def(None))

    # catalog opens its own session via the module-level SessionLocal; point it at
    # the in-memory test engine (StaticPool shares the one connection).
    monkeypatch.setattr(catalog, "SessionLocal", sessionmaker(bind=db_engine))

    cat = catalog.build_dynamic_catalog(USER)
    by_name = {n["label"]: n for n in cat["nodes"]}
    assert by_name["ok"]["valid"] is True
    assert by_name["broken"]["valid"] is False        # invalid ones still listed, just flagged
    assert "subgraph" in cat["categories"]
