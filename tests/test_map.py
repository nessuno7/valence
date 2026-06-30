"""
Map node coverage — deterministic builder-level validation (no live Temporal):

  - a graph: Collection[IntBox] trigger ─► map ◄─ subgraph_reference ─► collection sink
  - the map node's *dynamic* ports resolve to the processor's element type
    (Collection[IntBox]), driven by the referenced subgraph's A->A boundary
  - the referenced subgraph must be a single-in / single-out A->A processor
  - a subgraph_reference can only feed a map node

The per-element processor (v1_int_double: IntBox -> IntBox) is wrapped in a
subgraph and applied by the map over a Collection[IntBox].
"""
from app.workflow_engine.builders.workflow_builder import GraphBuilder
from app.workflow_engine.builders.subgraph_builder import SubgraphBuilder, Err
from app.workflow_engine.schemas.map_schema import Collection
from app.workflow_engine.schemas.common_contracts import IntBox
from tests.helpers import no_subgraph_lookup


def _errs(result) -> list[str]:
    return result.errors if isinstance(result, Err) else []


def _double_subgraph():
    # IntBox -> IntBox processor as a subgraph: one unconnected node → external
    # in/out "p.default" (IntBox), i.e. a valid single-in/single-out A->A processor.
    return SubgraphBuilder(no_subgraph_lookup).add_node("p", "v1_int_double").build()


def _map_graph(lookup):
    return (
        GraphBuilder(lookup)
        .add_node("ct", "v1_trigger_2")                                     # emits Collection[IntBox]
        .add_node("sr", "subgraph_reference", config={"subgraph_id": "double-id"})
        .add_node("m",  "map_node")
        .add_node("cs", "v1_int_collection_sink")
        .add_edge("ct", "default",    "m",  "collection")
        .add_edge("sr", "default",    "m",  "subgraph")
        .add_edge("m",  "collection", "cs", "default")
    )


def test_map_graph_is_valid():
    lookup = lambda sid: _double_subgraph() if sid == "double-id" else None
    g = _map_graph(lookup)
    assert _errs(g.validate_with_errors()) == [], g.validate_with_errors()
    assert g.validate() is True
    # the map's dynamic ports were resolved to Collection[<processor element type>].
    # Pydantic caches generic parametrisations, so the identity check holds.
    assert g._all_input_schemas["m"]["collection"] is Collection[IntBox]
    assert g._all_output_schemas["m"]["collection"] is Collection[IntBox]


def test_map_rejects_processor_with_multiple_outputs():
    # a gate exposes two output slots → not a valid single-out A->A map processor
    gate_sub = (
        SubgraphBuilder(no_subgraph_lookup)
        .add_node("g", "v1_gate", config={"condition": 5})
        .build()
    )
    lookup = lambda sid: gate_sub if sid == "double-id" else None
    errors = _errs(_map_graph(lookup).validate_with_errors())
    assert any("exactly one output slot" in e for e in errors), errors


def test_subgraph_reference_must_connect_to_map():
    lookup = lambda sid: _double_subgraph() if sid == "double-id" else None
    g = (
        GraphBuilder(lookup)
        .add_node("sr", "subgraph_reference", config={"subgraph_id": "double-id"})
        .add_node("cs", "v1_int_collection_sink")
        .add_edge("sr", "default", "cs", "default")          # ref wired to a non-map node
    )
    errors = _errs(g.validate_with_errors())
    assert any("can only connect to a map node" in e for e in errors), errors
