from app.workflow_engine.builders.graphs.graph_builder import GraphBuilder, Err
from app.workflow_engine.nodes.registry import registry
from tests.helpers import build_v1_example, no_subgraph_lookup, all_refs_valid
from tests import live
from tests.live import skip_if_offline


def _errs(result) -> list[str]:
    """Pull the error list out of a builder result (Err carries it; Ok means none)."""
    return result.errors if isinstance(result, Err) else []


def _has_error(result, keyword: str) -> bool:
    """Returns True if any error message contains the keyword."""
    return any(keyword in e for e in _errs(result))


def _has_warning(builder, keyword: str) -> bool:
    """Returns True if any non-blocking warning collected on the builder contains the keyword."""
    return any(keyword in w for w in builder._warnings)


def test_invalid_input_port():
    # edge connects to a port name that doesn't exist on the destination node
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "wrong_port")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "wrong_port"), f"Expected 'wrong_port' in errors: {errors}"


def test_schema_mismatch_inbound():
    # p1 is inserted before t2 so it is iterated first — inbound check fires
    # t2 outputs Collection[IntBox] but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("p1", "v1_proc_1")
        .add_node("t2", "v1_trigger_2")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "Collection[IntBox]"), f"Expected 'Collection[IntBox]' in errors: {errors}"


def test_invalid_output_slot():
    # edge uses a slot name that doesn't exist on the source node
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1", "v1_trigger_1")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "bad_slot", "sink", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "bad_slot"), f"Expected 'bad_slot' in errors: {errors}"


def test_schema_mismatch_outbound():
    # t2 is inserted before p1 so it is iterated first — outbound check fires
    # t2 outputs Collection[IntBox] but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t2", "v1_trigger_2")
        .add_node("p1", "v1_proc_1")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "Collection[IntBox]"), f"Expected 'Collection[IntBox]' in errors: {errors}"


def test_too_few_inputs():
    # v1_merger has two input ports ("str_int", "int_list"); only "str_int" is wired up
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1", "v1_trigger_1")
        .add_node("m1", "v1_merger")
        .add_edge("t1", "default", "m1", "str_int")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "int_list"), f"Expected 'int_list' (unconnected port) in errors: {errors}"


def test_too_few_outputs():
    # v1_gate has two output slots ("geq", "les"); only "geq" is wired up
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1", "v1_trigger_1")
        .add_node("g1", "v1_gate", config={"condition": 20})
        .add_node("sink", "v1_sink")
        .add_edge("t1", "default", "g1", "default")
        .add_edge("g1", "geq", "sink", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "les"), f"Expected 'les' (unconnected slot) in errors: {errors}"


def test_no_trigger():
    # empty graph — loop never runs, t stays False
    builder = GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "No trigger node found"), f"Expected trigger error in: {errors}"


def test_no_sink():
    # p1 has a self-loop to satisfy its output slot, but there is no sink node
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "default")
        .add_edge("p1", "default", "p1", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "No sink node found"), f"Expected sink error in: {errors}"


def test_config_invalid():
    # gate node present but config is missing the required 'condition' field
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("t1",   "v1_trigger_1")
        .add_node("g1",   "v1_gate", config={})   # condition missing
        .add_node("sink", "v1_sink")
        .add_edge("t1", "default", "g1",   "default")
        .add_edge("g1", "geq",    "sink",  "default")
        .add_edge("g1", "les",    "sink",  "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "config invalid"), f"Expected config error in: {errors}"
    assert _has_error(errors, "g1"), f"Expected node id 'g1' in config error: {errors}"


def test_good_graph():
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("p2",   "v1_proc_2")
        .add_node("m1",   "v1_merger")
        .add_node("p1",   "v1_proc_1")
        .add_node("g1",   "v1_gate", config={"condition": 20})
        .add_node("sink", "v1_sink")

        .add_edge("t2", "default", "p2", "default")
        .add_edge("t1", "default", "m1", "str_int")
        .add_edge("p2", "default", "m1", "int_list")
        .add_edge("m1", "default", "p1", "default")
        .add_edge("p1", "default", "g1", "default")
        .add_edge("g1", "geq", "sink", "default")
        .add_edge("g1", "les", "sink", "default")
    )

    assert builder.validate() is True
    assert _errs(builder.validate_with_errors()) == [], \
        f"Expected no errors for valid graph: {builder.validate_with_errors()}"


def test_folder_to_file_port_schema_mismatch():
    # folder_trigger emits a FolderRef; a file_head_sink "default" port expects a
    # FileRef. Wiring them must be rejected as a schema mismatch (FolderRef is a
    # distinct contract from FileRef, not an interchangeable list).
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("ft", "v1_folder_trigger")
        .add_node("hs", "v1_file_head_sink")
        .add_edge("ft", "default", "hs", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "Collection[FileRef]"), f"Expected 'Collection[FileRef]' in errors: {errors}"
    assert _has_error(errors, "FileRef"), f"Expected 'FileRef' in errors: {errors}"


def test_file_format_incompatible_warns():
    # v1_file_trigger may emit .xls/.csv/.xlsx; grouping_apply_decisions accepts only
    # .xls/.xlsx. The .csv it could emit is not accepted downstream — a non-blocking
    # warning, not an error (the port schemas still match: FileRef -> FileRef).
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("ft", "v1_file_trigger")
        .add_node("ga", "grouping_apply_decisions")
        .add_edge("ft", "default", "ga", "default")
    )
    builder.validate_with_errors()
    assert _has_warning(builder, ".csv"), f"Expected format warning about .csv: {builder._warnings}"
    assert _has_warning(builder, "does not accept"), f"Expected format warning: {builder._warnings}"
    # the incompatibility is a warning, never an edge error
    assert not _has_error(builder.validate_with_errors(), "does not accept")


def test_file_format_compatible_no_warning():
    # v1_file_trigger emits .xls/.csv/.xlsx; v1_file_filter accepts
    # .csv/.xls/.xlsx/.feather, a superset — every emitted format is accepted, so no
    # format warning is raised.
    builder = (
        GraphBuilder(no_subgraph_lookup, all_refs_valid, registry)
        .add_node("ft", "v1_file_trigger")
        .add_node("ff", "v1_file_filter")
        .add_edge("ft", "default", "ff", "default")
    )
    builder.validate_with_errors()
    assert not _has_warning(builder, "does not accept"), \
        f"Expected no format warning for a superset acceptor: {builder._warnings}"


@skip_if_offline
def test_run_example_workflow():
    # Drive the real path: create the graph via /graphs/, start it via /runs/, and
    # poll /runs/{id}/status — no BaseExecutorInput / GraphExecutor coupling, so
    # engine-internal refactors don't touch this test.
    graph_id = live.create_graph_from(build_v1_example(), "v1_example")
    workflow_id = live.start_run(graph_id)
    status = live.poll_for_status(workflow_id, "COMPLETED", timeout=live.LOOP_POLL_TIMEOUT)
    # the status surfaces per-sink outputs under `result`, keyed by sink node id;
    # each sink emits a dict of named fields.
    result = status.get("result") or {}
    assert "sink" in result, f"expected sink output in result: {result}"
    fields = result["sink"]
    assert "number" in fields and "name" in fields, fields
