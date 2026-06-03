import asyncio
import os
from temporalio.client import Client
from temporalio.worker import Worker, Interceptor
from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from ..engine.executor import GrapExecutor
    from ..activities.builtin import node_runner

async def main():
    client = await Client.connect("localhost:7233")
    worker = Worker(
        client,
        task_queue="graph-executor",
        workflows=[GrapExecutor],
        activities=[node_runner],
    )
    print("Worker started, listening for tasks ...")
    await worker.run()

if __name__ == "__main__":
    asyncio.run(main())
