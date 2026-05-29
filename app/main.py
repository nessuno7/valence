from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from temporalio.client import Client
from pydantic import BaseModel
import asyncio
import uuid
import os
from pydantic import ValidationError

@asynccontextmanager
async def lifespan(app: FastAPI):
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    app.state.temporal = await Client.connect(f"{host}:{port}")
    yield
    

app = FastAPI(lifespan=lifespan)

async def get_client(request: Request) -> Client:
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    return await Client.connect(f"{host}:{port}")


@app.post("/workflows/{workflowId}/start")
async def start_workflow(workflowId: int, request: Request):
    print("Running Workflow ...")
    client = await get_client(request=request)
    handle = await client.start_workflow(
        "SayHelloWorkflow",
        "Temporal",
        id=f"workflow-{workflowId}-{uuid.uuid4()}",
        task_queue="demo-queue",
    )
    
    return {"handle-id": handle.id}

@app.get("/workflow/{workflowId}/logs")
async def log_workflow(workflowId: str, request: Request):
    client = await get_client(request=request)
    handle = client.get_workflow_handle(workflowId)

    status = await handle.query("current_status")
    stage= await handle.query("current_stage")

    
    return {"Current Status": status, "Task #": stage}

@app.post("/workflow/{workflowId}/pause")
async def pause_workflow(workflowId: str, request: Request):
    client = await get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.signal("pause")

    return {"paused": True}

@app.post("/workflow/{workflowId}/resume")
async def resume_workflow(workflowId: str, request: Request):
    client = await get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.signal("resume")

    return {"resumed": True}

@app.post("/workflow/{workflowId}/cancel")
async def cancel(workflowId: str, request: Request):
    client = await get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.cancel()
    return {"cancelled": True}


#############################   ERROR HANDLERS

@app.exception_handler(ValidationError)
async def validation_error_handler(request: Request, exc: ValidationError):
    return error_response(422, "Validation failed", exc.errors())








