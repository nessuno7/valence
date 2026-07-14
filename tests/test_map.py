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
from app.workflow_engine.builders.graphs.workflow_builder import GraphBuilder
from app.workflow_engine.nodes.registry import _registry
from app.workflow_engine.builders.graphs.subgraph_builder import SubgraphBuilder, Ok, Err
from app.workflow_engine.dev.map_schema import Collection
from app.workflow_engine.dev.common_contracts import IntBox
from tests.helpers import no_subgraph_lookup, all_refs_valid


def _errs(result) -> list[str]:
    return result.errors if isinstance(result, Err) else []


def _double_subgraph():
    # IntBox -> IntBox processor as a subgraph: one unconnected node → external
    # in/out "p.default" (IntBox), i.e. a valid single-in/single-out A->A processor.
    return SubgraphBuilder(no_subgraph_lookup, all_refs_valid, _registry).add_node("p", "v1_int_double").build()


def _map_graph(lookup):
    return (
        GraphBuilder(lookup, all_refs_valid, _registry)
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
        SubgraphBuilder(no_subgraph_lookup, all_refs_valid, _registry)
        .add_node("g", "v1_gate", config={"condition": 5})
        .build()
    )
    lookup = lambda sid: gate_sub if sid == "double-id" else None
    errors = _errs(_map_graph(lookup).validate_with_errors())
    assert any("exactly one output slot" in e for e in errors), errors


def test_subgraph_reference_must_connect_to_map():
    lookup = lambda sid: _double_subgraph() if sid == "double-id" else None
    g = (
        GraphBuilder(lookup, all_refs_valid, _registry)
        .add_node("sr", "subgraph_reference", config={"subgraph_id": "double-id"})
        .add_node("cs", "v1_int_collection_sink")
        .add_edge("sr", "default", "cs", "default")          # ref wired to a non-map node
    )
    errors = _errs(g.validate_with_errors())
    assert any("can only connect to a map node" in e for e in errors), errors


# ─────────────────────────────────────────────────────────────────────────────
# map in map — a subgraph that is ITSELF a map can be the per-element body of an
# outer map. Structurally supported (validates as an A->A processor), but the
# builder currently loses the inner element type — see the xfails below.
# ─────────────────────────────────────────────────────────────────────────────

def _map_subgraph_builder():
    # A subgraph that IS a map: subgraph_reference(double) ─► map. The map's
    # `subgraph` port is wired internally; its `collection` port/slot are left
    # unconnected, so they form the subgraph's single A->A boundary — exactly the
    # shape a subgraph_reference requires, so this can feed an OUTER map.
    return (
        SubgraphBuilder(lambda sid: _double_subgraph() if sid == "double-id" else None, all_refs_valid, _registry)
        .add_node("isr", "subgraph_reference", config={"subgraph_id": "double-id"})
        .add_node("im",  "map_node")
        .add_edge("isr", "default", "im", "subgraph")
    )


def _map_subgraph_def():
    return _map_subgraph_builder().build()


def test_map_in_map_subgraph_validates_as_processor():
    # The nesting itself works: a map-containing subgraph is accepted and exposes
    # exactly one input port / one output slot, so an outer map will accept it.
    res = _map_subgraph_builder().validate_with_errors()
    assert isinstance(res, Ok), _errs(res)
    assert len(res.schema.external_input_ports) == 1, res.schema.external_input_ports
    assert len(res.schema.external_output_slots) == 1, res.schema.external_output_slots


def test_map_in_map_preserves_inner_element_type():
    res = _map_subgraph_builder().validate_with_errors()
    assert isinstance(res, Ok), _errs(res)
    boundary_out = next(iter(res.schema.external_output_slots.values()))
    boundary_in = next(iter(res.schema.external_input_ports.values()))
    assert boundary_out is Collection[IntBox]
    assert boundary_in is Collection[IntBox]


def test_outer_map_over_map_subgraph_resolves_nested_type():
    map_sub = _map_subgraph_def()
    lookup = lambda sid: (
        _double_subgraph() if sid == "double-id"
        else map_sub if sid == "inner-id"
        else None
    )
    g = (
        GraphBuilder(lookup, all_refs_valid, _registry)
        .add_node("osr", "subgraph_reference", config={"subgraph_id": "inner-id"})
        .add_node("om",  "map_node")
        .add_edge("osr", "default", "om", "subgraph")
    )
    # Full-graph errors (no trigger/sink here) are irrelevant — we only assert how
    # the outer map's dynamic ports resolved from the nested map subgraph.
    g.validate_with_errors()
    assert g._all_input_schemas["om"]["collection"] is Collection[Collection[IntBox]]
    assert g._all_output_schemas["om"]["collection"] is Collection[Collection[IntBox]]
