from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.service import RPCError
from dotenv import load_dotenv
import uuid
import os
from pydantic import ValidationError
from pathlib import Path

from tests.helpers import build_v1_example
from app.workflow_engine.engine.executor import GrapExecutor

load_dotenv(Path(__file__).parent.parent / ".env")

@asynccontextmanager
async def lifespan(app: FastAPI):
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    app.state.temporal = await Client.connect(
        f"{host}:{port}",
        data_converter=pydantic_data_converter,
    )
    yield


app = FastAPI(lifespan=lifespan)

def get_client(request: Request) -> Client:
    return request.app.state.temporal


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/workflows/start")
async def start_workflow(request: Request):
    graph = build_v1_example()
    client = get_client(request)
    handle = await client.start_workflow(
        GrapExecutor.run,
        graph,
        id=f"v1-example-{uuid.uuid4()}",
        task_queue="graph-executor",
    )
    return {"workflow-id": handle.id}


@app.get("/workflows/{workflowId}/status")
async def get_status(workflowId: str, request: Request):
    client = get_client(request)
    handle = client.get_workflow_handle(workflowId)
    status = await handle.query(GrapExecutor.status)
    completed = await handle.query(GrapExecutor.completed_tasks)
    return {"status": status, "completed_tasks": completed}


@app.post("/workflows/{workflowId}/pause")
async def pause_workflow(workflowId: str, request: Request):
    client = get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.signal(GrapExecutor.pause)
    return {"paused": True}


@app.post("/workflows/{workflowId}/force-pause")
async def force_pause_workflow(workflowId: str, request: Request):
    client = get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.signal(GrapExecutor.force_pause)
    return {"force_paused": True}


@app.post("/workflows/{workflowId}/resume")
async def resume_workflow(workflowId: str, request: Request):
    client = get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.signal(GrapExecutor.resume)
    return {"resumed": True}


@app.post("/workflows/{workflowId}/cancel")
async def cancel_workflow(workflowId: str, request: Request):
    client = get_client(request)
    handle = client.get_workflow_handle(workflowId)
    await handle.cancel()
    return {"cancelled": True}


#############################   ERROR HANDLERS

@app.exception_handler(ValidationError)
async def validation_error_handler(request: Request, exc: ValidationError):
    return JSONResponse(422, "Validation failed", exc.errors())

@app.exception_handler(RPCError)
async def temporal_rpc_error_handler(request: Request, exc: RPCError):
    if "workflow execution already completed" in str(exc):
        raise HTTPException(status_code=409, detail="Workflow already completed — cannot send signals to a finished workflow")
    if "not found" in str(exc).lower():
        raise HTTPException(status_code=404, detail="Workflow not found")
    raise HTTPException(status_code=500, detail=str(exc))
