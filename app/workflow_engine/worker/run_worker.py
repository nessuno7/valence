import asyncio
import os
import warnings
from concurrent.futures import ThreadPoolExecutor
from temporalio.client import Client
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions
from temporalio import workflow
from temporalio.contrib.pydantic import pydantic_data_converter

warnings.filterwarnings("ignore", message="ActivityError exception in shielded future")

with workflow.unsafe.imports_passed_through():
    from ..engine.executor import GrapExecutor
    from ..engine.subgraph_executor import SubgraphExecutor
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files
    from ..activities.get_subgraph import get_subgraph

async def main():
    client = await Client.connect(
        "localhost:7233",
        data_converter=pydantic_data_converter,
    )
    # Sync activities (e.g. the DB-backed subgraph fetch) run here in a thread
    # pool so their blocking I/O never stalls the worker's event loop. Temporal
    # requires max_workers >= max_concurrent_activities (default 100), so keep
    # this at least as large. The DB pool (10 + 20 overflow) is the real ceiling
    # for DB-bound activities — extra threads simply queue on the pool.
    activity_executor = ThreadPoolExecutor(max_workers=100)
    worker = Worker(
        client,
        task_queue="graph-executor",
        workflows=[GrapExecutor, SubgraphExecutor],
        activities=[node_runner, cleanup_run_files, get_subgraph],
        activity_executor=activity_executor,
        workflow_runner=SandboxedWorkflowRunner(
            restrictions=SandboxRestrictions.default.with_passthrough_modules("pydantic_core")
        ),
    )
    print("Worker started, listening for tasks ...")
    await worker.run()

if __name__ == "__main__":
    asyncio.run(main())
