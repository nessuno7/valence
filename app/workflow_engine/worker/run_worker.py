import asyncio
import os
import warnings
from temporalio.client import Client
from temporalio.worker import Worker
from temporalio.worker.workflow_sandbox import SandboxedWorkflowRunner, SandboxRestrictions
from temporalio import workflow
from temporalio.contrib.pydantic import pydantic_data_converter

warnings.filterwarnings("ignore", message="ActivityError exception in shielded future")

with workflow.unsafe.imports_passed_through():
    from ..engine.executor import GrapExecutor
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files

async def main():
    client = await Client.connect(
        "localhost:7233",
        data_converter=pydantic_data_converter,
    )
    worker = Worker(
        client,
        task_queue="graph-executor",
        workflows=[GrapExecutor],
        activities=[node_runner, cleanup_run_files],
        workflow_runner=SandboxedWorkflowRunner(
            restrictions=SandboxRestrictions.default.with_passthrough_modules("pydantic_core")
        ),
    )
    print("Worker started, listening for tasks ...")
    await worker.run()

if __name__ == "__main__":
    asyncio.run(main())
