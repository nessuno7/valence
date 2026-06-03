import asyncio
import uuid
import os
from temporalio.client import Client

from ..builders.example_graph import build_v1_example
from ..engine.executor import GrapExecutor


async def main():
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    client = await Client.connect(f"{host}:{port}")

    graph = build_v1_example()

    result = await client.execute_workflow(
        GrapExecutor.run,
        graph,
        id=f"v1-example-{uuid.uuid4()}",
        task_queue="graph-executor",
    )

    print("Workflow finished:", result)


if __name__ == "__main__":
    asyncio.run(main())
