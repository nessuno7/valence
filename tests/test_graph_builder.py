import asyncio
import uuid
import os
import pytest
import httpx
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from app.workflow_engine.builders.workflow_builder import GraphBuilder
from tests.helpers import build_v1_example
from app.workflow_engine.engine.executor import GrapExecutor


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


def test_invalid_input_port():
    # edge connects to a port name that doesn't exist on the destination node
    builder = (
        GraphBuilder("test_invalid_input_port")
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "wrong_port")
    )
    assert builder.validate() is False


def test_schema_mismatch_inbound():
    # p1 is inserted before t2 so it is iterated first — inbound check fires
    # t2 outputs IntListData but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder("test_schema_mismatch_inbound")
        .add_node("p1", "v1_proc_1")
        .add_node("t2", "v1_trigger_2")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False


def test_invalid_output_slot():
    # edge uses a slot name that doesn't exist on the source node
    builder = (
        GraphBuilder("test_invalid_output_slot")
        .add_node("t1", "v1_trigger_1")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "bad_slot", "sink", "default")
    )
    assert builder.validate() is False


def test_schema_mismatch_outbound():
    # t2 is inserted before p1 so it is iterated first — outbound check fires
    # t2 outputs IntListData but p1's "default" port expects TriggerOutput
    builder = (
        GraphBuilder("test_schema_mismatch_outbound")
        .add_node("t2", "v1_trigger_2")
        .add_node("p1", "v1_proc_1")
        .add_edge("t2", "default", "p1", "default")
    )
    assert builder.validate() is False


def test_too_few_inputs():
    # v1_merger has two input ports ("str_int", "int_list"); only "str_int" is wired up
    builder = (
        GraphBuilder("test_too_few_inputs")
        .add_node("t1", "v1_trigger_1")
        .add_node("m1", "v1_merger")
        .add_edge("t1", "default", "m1", "str_int")
    )
    assert builder.validate() is False


def test_too_few_outputs():
    # v1_gate has two output slots ("geq", "les"); only "geq" is wired up
    builder = (
        GraphBuilder("test_too_few_outputs")
        .add_node("t1", "v1_trigger_1")
        .add_node("g1", "v1_gate")
        .add_node("sink", "v1_sink")
        .add_edge("t1", "default", "g1", "default")
        .add_edge("g1", "geq", "sink", "default")
    )
    assert builder.validate() is False


def test_no_trigger():
    # empty graph — loop never runs, t stays False
    builder = GraphBuilder("test_no_trigger")
    assert builder.validate() is False


def test_no_sink():
    # p1 has a self-loop to satisfy its output slot, but there is no sink node
    builder = (
        GraphBuilder("test_no_sink")
        .add_node("t1", "v1_trigger_1")
        .add_node("p1", "v1_proc_1")
        .add_edge("t1", "default", "p1", "default")
        .add_edge("p1", "default", "p1", "default")
    )
    assert builder.validate() is False

def test_good_graph():
    builder = (
        GraphBuilder("v1_example")

        .add_node("t1",   "v1_trigger_1")
        .add_node("t2",   "v1_trigger_2")
        .add_node("p2",   "v1_proc_2")
        .add_node("m1",   "v1_merger")
        .add_node("p1",   "v1_proc_1")
        .add_node("g1",   "v1_gate")
        .add_node("sink", "v1_sink")

        # t2 → p2 (list doubling)
        .add_edge("t2", "default", "p2", "default")

        # t1 → merger str_int port
        .add_edge("t1", "default", "m1", "str_int")

        # p2 → merger int_list port
        .add_edge("p2", "default", "m1", "int_list")

        # merger → preproc_1
        .add_edge("m1", "default", "p1", "default")

        # preproc_1 → gate
        .add_edge("p1", "default", "g1", "default")

        # gate → sink (both branches map to same "default" port, only one fires at runtime)
        .add_edge("g1", "geq", "sink", "default")
        .add_edge("g1", "les", "sink", "default")
    )

    assert builder.validate() is True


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
        result = await client.execute_workflow(
            GrapExecutor.run,
            graph,
            id=f"v1-example-{uuid.uuid4()}",
            task_queue="graph-executor",
        )
        return result

    result = asyncio.run(_run())
    assert result == {}
