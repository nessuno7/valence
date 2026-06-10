# trigger, pause, resume, status
import uuid
from datetime import timedelta
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.service import RPCError, RPCStatusCode

from app.db.session import get_db
from app.db.repositories import workflow_runs
from app.db.repositories import graphs as graphs_repo
from app.api.deps import MOCK_USER_ID
from app.workflow_engine.core.graph_def import GraphDef
from app.workflow_engine.engine.executor import GrapExecutor
from app.workflow_engine.builders.workflow_builder import GraphBuilder

router = APIRouter(prefix="/runs", tags=["runs"])

TASK_QUEUE = "graph-executor"
NAMESPACE = "default"


def _get_client(request: Request):
    return request.app.state.temporal


async def _check_worker_running(client) -> bool:
    resp = await client.service_client.describe_task_queue(
        DescribeTaskQueueRequest(
            namespace=NAMESPACE,
            task_queue=TaskQueue(name=TASK_QUEUE),
            task_queue_type=1,  # TASK_QUEUE_TYPE_WORKFLOW
        )
    )
    return len(resp.pollers) > 0


async def _query_status(handle) -> dict | None:
    # status() now returns {phase, pending, completed, message} — single
    # round trip, no need for the separate completed_tasks query.
    try:
        return await handle.query(GrapExecutor.status, rpc_timeout=timedelta(seconds=5))
    except RPCError as e:
        if e.status == RPCStatusCode.DEADLINE_EXCEEDED:
            return None
        raise


async def _resolve_query(handle, client) -> dict:
    status = await _query_status(handle)
    if status is None:
        worker_up = await _check_worker_running(client)
        detail = (
            f"No worker running on task queue '{TASK_QUEUE}'"
            if not worker_up
            else "Query timed out — workflow may be stuck"
        )
        raise HTTPException(status_code=503, detail=detail)
    return status


# --- trigger a run ---
@router.post("/", status_code=201)
async def start_run(graph_id: str, request: Request, db: Session = Depends(get_db)):
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        raise HTTPException(status_code=404, detail="Graph not found")

    graph_def = GraphDef(nodes=graph_row.nodes, edges=graph_row.edges)

    b = GraphBuilder("_")
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    errors = b.validate_with_errors()
    if errors:
        raise HTTPException(status_code=422, detail={"error": "Graph structure is invalid", "validation_errors": errors})

    workflow_id = f"run-{graph_id}-{uuid.uuid4()}"


    handle = await _get_client(request).start_workflow(
        GrapExecutor.run,
        graph_def,
        id=workflow_id,
        task_queue=TASK_QUEUE,
        execution_timeout=timedelta(hours=1),
    )

    run = workflow_runs.save_run(db, workflow_id=handle.id, user_id=MOCK_USER_ID, graph_id=graph_id)
    return {"workflow_id": run.workflow_id, "graph_id": run.graph_id}


# --- list all runs for a graph ---
@router.get("/graph/{graph_id}")
def list_runs(graph_id: str, db: Session = Depends(get_db)):
    if graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id) is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    return workflow_runs.list_runs_for_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)


# --- get status from Temporal ---
@router.get("/{workflow_id}/status")
async def get_run_status(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    return await _resolve_query(handle, client)
    # → {phase, pending, completed, pending_nodes, completed_nodes, message}


# --- get Temporal event history ---
@router.get("/{workflow_id}/history")
async def get_run_history(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    handle = _get_client(request).get_workflow_handle(workflow_id)
    history = await handle.fetch_history()
    return {"workflow_id": workflow_id, "events": [str(e) for e in history.events]}


# --- get a single run (DB + live status) ---
@router.get("/{workflow_id}")
async def get_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    run = workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    status = await _resolve_query(handle, client)
    return {
        "workflow_id": run.workflow_id,
        "graph_id": run.graph_id,
        "status": status,        # dict: {phase, pending, completed, message}
    }


# --- pause (soft) ---
@router.post("/{workflow_id}/pause")
async def pause_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GrapExecutor.pause)
    return {"paused": True}


# --- force pause ---
@router.post("/{workflow_id}/force-pause")
async def force_pause_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GrapExecutor.force_pause)
    return {"force_paused": True}


# --- resume ---
@router.post("/{workflow_id}/resume")
async def resume_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GrapExecutor.resume)
    return {"resumed": True}


# --- cancel ---
@router.post("/{workflow_id}/cancel")
async def cancel_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).cancel()
    return {"cancelled": True}


# --- user input ---
class ProvideInputBody(BaseModel):
    node_id: str
    value: dict        # the user's input == the node's runtime config, e.g. {"number": 7, "name": "x"} or {"condition": 3}

@router.post("/{workflow_id}/input")
async def provide_input(
    workflow_id: str,
    body: ProvideInputBody,
    request: Request,
    db: Session = Depends(get_db),
):
    # 1. same ownership/existence check as every other run endpoint
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)

    # 2. enforce "only when the node is actually asking" — query live status first.
    #    _resolve_query already handles worker-down (503) / query timeout for you.
    
    status = await _resolve_query(handle, client)
    awaiting = status.get("awaiting_input", {})          # {node_id: incoming_payload}
    if body.node_id not in awaiting:
        raise HTTPException(
            status_code=409,
            detail=f"Node '{body.node_id}' is not awaiting input "
                   f"(currently asking: {list(awaiting)})",
        )

    # 3. deliver the value to the workflow — same signal mechanism as pause/resume
    await handle.signal(GrapExecutor.provide_input, args=[body.node_id, body.value])
    return {"provided": True, "node_id": body.node_id}
