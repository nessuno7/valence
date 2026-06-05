import asyncio
import os
from temporalio.client import Client
from temporalio.worker import Worker, Interceptor
from temporalio import workflow

with workflow.unsafe.imports_passed_through():
    from workflows.demo_workflow import SayHelloWorkflow
    from workflows.activities import greet, increment

# Create interceptor to see what task the Worker is doing at the moment


async def main():
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    client = await Client.connect(f"{host}:{port}")
    worker = Worker(
        client,
        task_queue="demo-queue", # Just a name
        workflows=[SayHelloWorkflow], # List of all supported workflows
        activities=[greet, increment], # List of all suppoert activities
    )
    print("Worker started.")
    await worker.run()

if __name__ == "__main__":
    asyncio.run(main())