import asyncio
import uuid
import os
import pytest
import httpx
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from app.workflow_engine.builders.workflow_builder import GraphBuilder
from tests.helpers import build_v1_example, build_v1_folder_pipeline, no_subgraph_lookup
from app.workflow_engine.engine.executor import GraphExecutor
from app.workflow_engine.engine.input_class.executor_input import BaseExecutorInput
from app.api.deps import MOCK_USER_ID


def _temporal_reachable() -> bool:
    try:
        httpx.get("http://localhost:8000/health", timeout=2).raise_for_status()
        return True
    except Exception:
        return False


skip_if_offline = pytest.mark.skipif(
    not _temporal_reachable(),
    reason="Stack not reachable — start Temporal + worker before running this test",
)


def _has_error(errors: list[str], keyword: str) -> bool:
    """Returns True if any error message contains the keyword."""
    return any(keyword in e for e in errors)


def test_invalid_input_port():
    # edge connects to a port name that doesn't exist on the destination node
    builder = (
        GraphBuilder("test_invalid_input_port", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "wrong_port")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "wrong_port"), f"Expected 'wrong_port' in errors: {errors}"


def test_schema_mismatch_inbound():
    # p1 is inserted before t2 so it is iterated first — inbound check fires
    # t2 outputs IntListData but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder("test_schema_mismatch_inbound", no_subgraph_lookup)
        .add_node("p1", "v1_proc_1")
        .add_node("t2", "v1_trigger_2")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "IntListData"), f"Expected 'IntListData' in errors: {errors}"


def test_invalid_output_slot():
    # edge uses a slot name that doesn't exist on the source node
    builder = (
        GraphBuilder("test_invalid_output_slot", no_subgraph_lookup)
        .add_node("t1", "v1_trigger_1")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "bad_slot", "sink", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "bad_slot"), f"Expected 'bad_slot' in errors: {errors}"


def test_schema_mismatch_outbound():
    # t2 is inserted before p1 so it is iterated first — outbound check fires
    # t2 outputs IntListData but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder("test_schema_mismatch_outbound", no_subgraph_lookup)
        .add_node("t2", "v1_trigger_2")
        .add_node("p1", "v1_proc_1")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "IntListData"), f"Expected 'IntListData' in errors: {errors}"


def test_too_few_inputs():
    # v1_merger has two input ports ("str_int", "int_list"); only "str_int" is wired up
    builder = (
        GraphBuilder("test_too_few_inputs", no_subgraph_lookup)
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
        GraphBuilder("test_too_few_outputs", no_subgraph_lookup)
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
    builder = GraphBuilder("test_no_trigger", no_subgraph_lookup)
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "No trigger node found"), f"Expected trigger error in: {errors}"


def test_no_sink():
    # p1 has a self-loop to satisfy its output slot, but there is no sink node
    builder = (
        GraphBuilder("test_no_sink", no_subgraph_lookup)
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
        GraphBuilder("test_config_invalid", no_subgraph_lookup)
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
        GraphBuilder("v1_example", no_subgraph_lookup)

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
    assert builder.validate_with_errors() == [], \
        f"Expected no errors for valid graph: {builder.validate_with_errors()}"


def test_folder_pipeline_valid():
    # folder_trigger -> folder_loop (file_filter body) -> folder_download_sink.
    # Exercises the folder node contracts wiring and the loop cycle recognition
    # for a BaseFolderLoop (continue/loop/break/start ports).
    g = build_v1_folder_pipeline()
    builder = GraphBuilder("v1_folder_pipeline", no_subgraph_lookup)
    builder._nodes, builder._edges = g.nodes, g.edges
    assert builder.validate() is True
    assert builder.validate_with_errors() == [], \
        f"Expected no errors for valid folder pipeline: {builder.validate_with_errors()}"


def test_folder_pipeline_with_filter_config_builds():
    # Build-only: folder input -> folder loop -> file_filter (column="number",
    # keep rows > 5) -> folder download sink. Asserts the graph validates and the
    # processor carries the requested config; nothing is executed.
    g = build_v1_folder_pipeline(column="number", threshold=5)
    builder = GraphBuilder("v1_folder_pipeline_number_gt_5", no_subgraph_lookup)
    builder._nodes, builder._edges = g.nodes, g.edges

    assert builder.validate() is True
    assert builder.validate_with_errors() == [], builder.validate_with_errors()
    assert g.nodes["filt"].config == {"column": "number", "threshold": 5}


def test_folder_to_file_port_schema_mismatch():
    # folder_trigger emits a FolderRef; a file_head_sink "default" port expects a
    # FileRef. Wiring them must be rejected as a schema mismatch (FolderRef is a
    # distinct contract from FileRef, not an interchangeable list).
    builder = (
        GraphBuilder("v1_folder_mismatch", no_subgraph_lookup)
        .add_node("ft", "v1_folder_trigger")
        .add_node("hs", "v1_file_head_sink")
        .add_edge("ft", "default", "hs", "default")
    )
    assert builder.validate() is False
    errors = builder.validate_with_errors()
    assert _has_error(errors, "schema mismatch"), f"Expected 'schema mismatch' in errors: {errors}"
    assert _has_error(errors, "FolderRef"), f"Expected 'FolderRef' in errors: {errors}"
    assert _has_error(errors, "FileRef"), f"Expected 'FileRef' in errors: {errors}"


@skip_if_offline
def test_run_example_workflow():
    async def _run():
        host = os.getenv("TEMPORAL_HOST", "localhost")
        port = os.getenv("TEMPORAL_PORT", "7233")
        client = await Client.connect(
            f"{host}:{port}",
            data_converter=pydantic_data_converter,
        )
        graph = build_v1_example()
        # GraphExecutor.run(self, workflow_input) now takes a single BaseExecutorInput
        # carrying the graph def + user id.
        result = await client.execute_workflow(
            GraphExecutor.run,
            BaseExecutorInput(graph_def=graph, user_id=MOCK_USER_ID),
            id=f"v1-example-{uuid.uuid4()}",
            task_queue="graph-executor",
        )
        return result

    result = asyncio.run(_run())
    # run() returns the per-sink outputs keyed by sink node id
    # (self._final_msg_to_user). Each sink emits a dict of named fields.
    assert isinstance(result, dict)
    assert "sink" in result, f"expected sink output in result: {result}"
    fields = result["sink"]
    assert isinstance(fields, dict), fields
    assert "number" in fields and "name" in fields, fields
