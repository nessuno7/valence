from contextlib import asynccontextmanager
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from temporalio.client import Client
from temporalio.contrib.pydantic import pydantic_data_converter
from temporalio.service import RPCError, RPCStatusCode
from dotenv import load_dotenv
import uuid
import os
from pydantic import ValidationError
from pathlib import Path

from app.workflow_engine.engine.graph_executor import GraphExecutor
from app.core.config import settings
from app.db.session import create_tables
from app.api.routers.graphs import router as graphs_router
from app.api.routers.workflow_runs import router as runs_router
from app.api.routers.node_types import router as node_types_router
from app.api.routers.schema_types import router as schema_types_router
from app.api.routers.contract_types import router as contract_types_router
from app.api.routers.schemas import router as schemas_router
from app.api.routers.contracts import router as contracts_router
from app.api.routers.cloud_files import router as cloud_files_router
from app.api.routers.subgraphs import router as subgraphs_router
from app.api.routers.resources import router as resources_router
from app.api.routers.user_nodes import router as user_nodes_router
from app.api.routers.child_runs import router as child_runs_router

load_dotenv(Path(__file__).parent.parent / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_tables()
    host = os.getenv("TEMPORAL_HOST", "localhost")
    port = os.getenv("TEMPORAL_PORT", "7233")
    client = await Client.connect(
        f"{host}:{port}",
        data_converter=pydantic_data_converter,
    )
    app.state.temporal = client
    # Temporal Python SDK's Client has no public close(); gRPC channel is
    # released on GC at process exit, so no explicit teardown is needed.
    yield


app = FastAPI(lifespan=lifespan)

#############################   CORS
# Allow the Vite frontend (dev server on :5173) to call this API from the
# browser. Without this the browser blocks cross-origin XHR/fetch with no
# Access-Control-Allow-Origin header on the response.
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.cors_allow_origins.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
#############################   END CORS

app.include_router(graphs_router)
app.include_router(runs_router)
app.include_router(node_types_router)
app.include_router(schema_types_router)
app.include_router(contract_types_router)
app.include_router(schemas_router)
app.include_router(contracts_router)
app.include_router(cloud_files_router)
app.include_router(subgraphs_router)
app.include_router(resources_router)
app.include_router(user_nodes_router)
app.include_router(child_runs_router)


@app.get("/health")
async def health():
    return {"status": "ok"}


# debug-only: fires hardcoded v1 example without touching the DB
@app.post("/debug/workflows/start")
async def debug_start_workflow(request: Request):
    from tests.helpers import build_v1_example  # lazy import — test helper, debug endpoint only
    graph = build_v1_example()
    handle = await request.app.state.temporal.start_workflow(
        GraphExecutor.run,
        graph,
        id=f"v1-example-{uuid.uuid4()}",
        task_queue="graph-executor",
    )
    return {"workflow_id": handle.id}


#############################   ERROR HANDLERS

@app.exception_handler(ValidationError)
async def validation_error_handler(request: Request, exc: ValidationError):
    return JSONResponse(status_code=422, content={"detail": "Validation failed", "errors": exc.errors()})

# Transient transport failures (the worker was briefly too busy to answer, a
# stream reset surfaced as "h2 protocol error: http2 error", or the server was
# momentarily unavailable). These cluster while a loop keeps the worker busy and
# do NOT mean the request truly failed — a 503 tells the caller to retry, which a
# polling client already does, instead of a 500 that paints a fatal error.
_TRANSIENT_RPC_CODES = frozenset({
    RPCStatusCode.DEADLINE_EXCEEDED,
    RPCStatusCode.UNAVAILABLE,
    RPCStatusCode.INTERNAL,
    RPCStatusCode.UNKNOWN,
    RPCStatusCode.CANCELLED,
})

@app.exception_handler(RPCError)
async def temporal_rpc_error_handler(request: Request, exc: RPCError):
    if "workflow execution already completed" in str(exc):
        raise HTTPException(status_code=409, detail="Workflow already completed — cannot send signals to a finished workflow")
    if "not found" in str(exc).lower():
        raise HTTPException(status_code=404, detail="Workflow not found")
    if exc.status in _TRANSIENT_RPC_CODES:
        raise HTTPException(status_code=503, detail=f"Temporal temporarily unavailable: {exc}")
    raise HTTPException(status_code=500, detail=str(exc))
