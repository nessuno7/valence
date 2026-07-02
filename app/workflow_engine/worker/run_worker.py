import asyncio
import warnings
from concurrent.futures import ThreadPoolExecutor
from temporalio.client import Client
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions
from temporalio import workflow
from temporalio.contrib.pydantic import pydantic_data_converter

from ...core.config import settings

warnings.filterwarnings("ignore", message="ActivityError exception in shielded future")


def _check_dialect_drivers() -> None:
    """Warn (never fail) at startup if a Dialect's DB driver isn't importable in this
    worker. The binding resolver builds a sync Engine per dialect, so the matching
    driver must ship in the worker image; a missing one otherwise only surfaces at
    run time when a node actually binds that dialect. Surfacing it here makes an
    image/dep mismatch obvious on boot. Non-fatal: a dev worker may legitimately lack
    a driver (e.g. pyodbc needs unixODBC) and still run every other dialect."""
    import importlib
    from ...db.enums import Dialect
    for dialect in Dialect:
        driver = dialect.driver
        if not driver:                       # sqlite has no separate driver
            continue
        try:
            importlib.import_module(driver)
        except ImportError:
            print(f"WARNING: driver '{driver}' for dialect '{dialect}' is not importable — "
                  f"{dialect} bindings will fail until it's installed in the worker image")

with workflow.unsafe.imports_passed_through():
    from ..engine.graph_executor import GraphExecutor
    from ..engine.subgraph_executor import SubgraphExecutor
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files
    from ..activities.get_subgraph import get_subgraph

async def main():
    # Single source of truth: settings (env-driven). In Docker TEMPORAL_HOST=temporal
    # reaches the service by name; on the host it defaults to localhost from .env.
    client = await Client.connect(
        f"{settings.temporal_host}:{settings.temporal_port}",
        data_converter=pydantic_data_converter,
    )
    # Sync activities (e.g. the DB-backed subgraph fetch) run here in a thread
    # pool so their blocking I/O never stalls the worker's event loop. Temporal
    # requires max_workers >= max_concurrent_activities, so the two are kept in
    # sync. The DB pool (10 + 20 overflow) is the real ceiling for DB-bound
    # activities, so 20 is plenty for local dev and keeps the worker's memory/
    # thread footprint small (raise both for higher throughput in production).
    ACTIVITY_CONCURRENCY = 20
    activity_executor = ThreadPoolExecutor(max_workers=ACTIVITY_CONCURRENCY)
    worker = Worker(
        client,
        task_queue="graph-executor",
        workflows=[GraphExecutor, SubgraphExecutor],
        activities=[node_runner, cleanup_run_files, get_subgraph],
        activity_executor=activity_executor,
        max_concurrent_activities=ACTIVITY_CONCURRENCY,
        workflow_runner=SandboxedWorkflowRunner(
            restrictions=SandboxRestrictions.default.with_passthrough_modules("pydantic_core")
        ),
    )
    _check_dialect_drivers()
    print("Worker started, listening for tasks ...")
    try:
        await worker.run()
    finally:
        # Flush the tail batch of LLM traces on graceful shutdown (SIGINT/normal
        # exit). The Langfuse client is created lazily by the LLM node, so look it
        # up via sys.modules: if the module was never imported, no LLM node ran and
        # there's nothing to flush — and we avoid pulling pydantic_ai/langfuse in
        # here. NOTE: SIGTERM (docker stop) bypasses this; lower flush_interval/
        # flush_at on the client if you need that case covered.
        import sys
        lf = sys.modules.get("app.langfuse_client.langfuse_client")
        if lf is not None and lf._client is not None:
            lf._client.langfuse.shutdown()

if __name__ == "__main__":
    asyncio.run(main())
