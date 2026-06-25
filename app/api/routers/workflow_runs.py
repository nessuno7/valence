# trigger, pause, resume, status
import os
import uuid
from datetime import timedelta
from pydantic import BaseModel
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.service import RPCError, RPCStatusCode
from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from functools import partial
from botocore.exceptions import ClientError

from app.db.session import get_db
from app.db.repositories import workflow_runs
from app.db.repositories.cloud_files import is_file_uploaded, delete_file_by_id, list_uploaded_batches, is_folder_uploaded,delete_batch, delete_completed_for_batch
from app.cloud_storage.object_store import ObjectStore, get_object_store
from app.workflow_engine.schemas.file_schema import FileRef, FolderRef
from app.db.repositories import graphs as graphs_repo
from app.db.repositories import subgraphs as subgraphs_repo
from app.api.deps import MOCK_USER_ID
from app.workflow_engine.core.graph_def import GraphDef
from app.workflow_engine.engine.executor import GraphExecutor
from app.workflow_engine.engine.input_class.executor_input import BaseExecutorInput
from app.workflow_engine.builders.workflow_builder import GraphBuilder
from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.nodes.sink import BaseCloudSinkNode
from app.workflow_engine.nodes.folder import BaseFolderNode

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


# Transport/transient query failures: the worker was too slow to answer (deadline),
# the connection hiccuped (a reset stream surfaces as "h2 protocol error: http2
# error"), or the server was briefly unavailable. None of these mean the workflow
# failed — they cluster while a loop keeps the worker busy and query tasks expire.
# Resolve them all to None so the caller takes the graceful "transient" path (503
# + worker-up check) instead of letting the error become a 500.
_TRANSIENT_QUERY_CODES = frozenset({
    RPCStatusCode.DEADLINE_EXCEEDED,
    RPCStatusCode.UNAVAILABLE,
    RPCStatusCode.INTERNAL,
    RPCStatusCode.UNKNOWN,
    RPCStatusCode.CANCELLED,
})


async def _query_status(handle) -> dict | None:
    # status() now returns {phase, pending, completed, message} — single
    # round trip, no need for the separate completed_tasks query.
    try:
        return await handle.query(GraphExecutor.status, rpc_timeout=timedelta(seconds=5))
    except RPCError as e:
        if e.status in _TRANSIENT_QUERY_CODES:
            return None
        raise


def _terminal_payload(phase: str, message: str, failed_node: str | None = None, result=None) -> dict:
    # Same shape as the live status() query so the frontend reads it uniformly;
    # node/count fields are empty for a finished run.
    return {
        "phase": phase,
        "pending": 0,
        "completed": 0,
        "pending_nodes": [],
        "completed_nodes": [],
        "awaiting_input": {},
        "message": message,
        "failed_node": failed_node,
        "result": result
    }


def _status_from_db(run) -> dict:
    return _terminal_payload(run.status, run.error_message or run.status.upper(), run.failed_node, run.result)


async def _terminal_outcome(handle, status_enum) -> dict:
    """Build a terminal status payload from a closed workflow. For FAILED, pull
    the ApplicationError cause (its .type / .details carry the node id + message)
    via result() — no history/proto walking needed."""
    if status_enum == WorkflowExecutionStatus.COMPLETED:
        result = await handle.result()
        return _terminal_payload("completed", "COMPLETED", result=result)
    if status_enum == WorkflowExecutionStatus.CANCELED:
        return _terminal_payload("cancelled", "CANCELLED")
    if status_enum == WorkflowExecutionStatus.TERMINATED:
        return _terminal_payload("terminated", "TERMINATED")
    if status_enum == WorkflowExecutionStatus.TIMED_OUT:
        return _terminal_payload("timed_out", "TIMED OUT")
    if status_enum == WorkflowExecutionStatus.FAILED:
        try:
            await handle.result()
            return _terminal_payload("failed", "FAILED")  # defensive: FAILED should raise
        except WorkflowFailureError as e:
            cause = e.cause  # ApplicationError proxy: .type, .details, .message
            details = list(getattr(cause, "details", None) or [])
            failed_node = details[0] if details else None
            message = details[1] if len(details) > 1 else getattr(cause, "message", str(cause))
            err_type = getattr(cause, "type", None)
            return _terminal_payload("failed", f"{err_type}: {message}" if err_type else message, failed_node)
    # CONTINUED_AS_NEW or anything unexpected
    return _terminal_payload("failed", f"Unexpected workflow status: {status_enum}")


async def _resolve_status(handle, client, db, *, workflow_id: str, user_id: str) -> dict:
    # 1. Cached terminal outcome → serve from DB, never touch Temporal again.
    run = workflow_runs.get_run(db, user_id=user_id, workflow_id=workflow_id)
    if run is not None and run.status is not None:
        return _status_from_db(run)

    # 2. Ask Temporal for the execution status (one cheap RPC).
    desc = await handle.describe()
    if desc.status == WorkflowExecutionStatus.RUNNING:
        # Live run → query the in-workflow status for node tints / awaiting_input.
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

    # 3. Terminal → build the outcome once, persist it, then serve.
    outcome = await _terminal_outcome(handle, desc.status)
    workflow_runs.save_terminal_status(
        db,
        workflow_id=workflow_id,
        status=outcome["phase"],
        failed_node=outcome["failed_node"],
        error_message=outcome["message"],
        result=outcome.get("result"),
    )
    return outcome


# --- trigger a run ---
@router.post("/", status_code=201)
async def start_run(
    graph_id: str,
    request: Request,
    db: Session = Depends(get_db),
    client: ObjectStore = Depends(get_object_store),
):
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        raise HTTPException(status_code=404, detail="Graph not found")

    graph_def = GraphDef(nodes=graph_row.nodes, edges=graph_row.edges)

    b = GraphBuilder("_", partial(subgraphs_repo.get_subgraph_def, db, MOCK_USER_ID))
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    errors = b.validate_with_errors()

    # File triggers have no edge input — their FileRef comes from an uploaded
    # object. For each file node: require an uploaded file (else collect an
    # error), and seed the resolved FileRef into the node's config so execute()
    # can emit it. The is_file_uploaded row is reused as the seed (no 2nd query).
    for node_id in b.get_file_nodes():
        supported = resolve(graph_def.nodes[node_id].type).supported_formats

        if issubclass(resolve(b._nodes[node_id].type), BaseFolderNode):
            # Folder trigger: a folder is one `batch_id` grouping many uploaded
            # files. Walk batches newest-first and seed the first that is fully
            # intact (every object still present) and valid. A batch with any
            # expired object is unusable as a whole — drop it and fall back to an
            # older intact one (mirrors get_current_file). Only error if none
            # survive.
            batch_ids = list_uploaded_batches(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id)
            if not batch_ids:
                errors.append(f"Node '{node_id}' (file input): no folder has been uploaded")
                continue

            seeded = False
            for batch_id in batch_ids:
                rows = is_folder_uploaded(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id, batch_id=batch_id)

                # any object gone → whole folder unusable: drop this batch, try older
                if any(client.stat(row.key) is None for row in rows):
                    for key in delete_batch(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id, batch_id=batch_id):
                        try:
                            client.delete(key)
                        except ClientError:
                            pass
                    continue

                bad = [
                    row.filename
                    for row in rows
                    if os.path.splitext(row.filename)[1].lower() not in [fmt.lower() for fmt in supported]
                ]
                if bad:
                    errors.append(
                        f"Node '{node_id}' (file input): unsupported file(s) {bad} (allowed: {supported})"
                    )
                    seeded = True  # a present, current batch — don't also report "expired"
                    break

                folder = FolderRef(files=[
                    FileRef(
                        id=row.id,
                        bucket=row.bucket,
                        key=row.key,
                        filename=row.filename,
                        content_type=row.content_type,
                        size_bytes=row.size_bytes,
                    )
                    for row in rows
                ])
                # this batch is the current folder: drop every other batch for the node
                old_keys = delete_completed_for_batch(db, user_id=MOCK_USER_ID, graph_id=graph_id, node_id=node_id, exclude_batch_id=batch_id)
                for key in old_keys:
                    try:
                        client.delete(key)
                    except ClientError:
                        pass
                graph_def.nodes[node_id].update_config(folder.model_dump())
                seeded = True
                break

            if not seeded:
                errors.append(f"Node '{node_id}' (file input): all uploaded files have expired — please re-upload")
            continue

        else:
            row = is_file_uploaded(db=db, graph_id=graph_id, node_id=node_id, user_id=MOCK_USER_ID)
            if row is None:
                errors.append(f"Node '{node_id}' (file input): no file has been uploaded")
                continue

            # The row says 'uploaded', but the object may have expired (2-day lifecycle
            # rule). Verify it's really there before seeding the FileRef — otherwise the
            # run starts and fails late on NoSuchKey. Clean the stale row and ask for a
            # re-upload instead.
            if client.stat(row.key) is None:
                delete_file_by_id(db, user_id=MOCK_USER_ID, file_id=row.id)
                errors.append(f"Node '{node_id}' (file input): uploaded file has expired — please re-upload")
                continue

            ext = os.path.splitext(row.filename)[1].lower()
            if ext not in [fmt.lower() for fmt in supported]:
                errors.append(
                    f"Node '{node_id}' (file input): '{row.filename}' has unsupported "
                    f"extension '{ext or '(none)'}' (allowed: {supported})"
                )
                continue

            file_ref = FileRef(
                id=row.id,
                bucket=row.bucket,
                key=row.key,
                filename=row.filename,
                content_type=row.content_type,
                size_bytes=row.size_bytes,
            )
            graph_def.nodes[node_id].update_config(file_ref.model_dump())

    # Cloud-output sinks persist their file under a durable, per-node prefix so it
    # survives run cleanup and stays downloadable. Seed that destination into the
    # node's config (server-controlled, not user input) — same seeding pattern as
    # the file triggers above.
    for sink_node_id, sink_node_def in graph_def.nodes.items():
        if issubclass(resolve(sink_node_def.type), BaseCloudSinkNode):
            sink_node_def.update_config({"dest_prefix": f"outputs/{graph_id}/{sink_node_id}/"})

    if errors:
        raise HTTPException(status_code=422, detail={"error": "Graph structure is invalid", "validation_errors": errors})


    workflow_id = f"run-{graph_id}-{uuid.uuid4()}"


    handle = await _get_client(request).start_workflow(
        GraphExecutor.run,
        BaseExecutorInput(graph_def=graph_def, user_id=MOCK_USER_ID),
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


# --- clear run history for a graph ---
# Deletes every run row for the graph. Any still-open workflow is terminated
# first (best-effort) so removing its row doesn't orphan it on Temporal — once
# the row is gone, the API can no longer reach it to terminate.
@router.delete("/graph/{graph_id}")
async def clear_runs(graph_id: str, request: Request, db: Session = Depends(get_db)):
    if graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id) is None:
        raise HTTPException(status_code=404, detail="Graph not found")

    client = _get_client(request)
    runs = workflow_runs.list_runs_for_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    for run in runs:
        try:
            await client.get_workflow_handle(run.workflow_id).terminate(reason="Clear runs from UI")
        except Exception:
            pass  # already closed / not found — fine, we're deleting it anyway

    deleted = workflow_runs.delete_runs_for_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    return {"deleted": deleted}


# --- get status from Temporal ---
@router.get("/{workflow_id}/status")
async def get_run_status(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    return await _resolve_status(handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID)
    # → {phase, pending, completed, pending_nodes, completed_nodes, message, awaiting_input, failed_node}


# --- download a file output ---
# A cloud-output sink (v1_file_download_sink) records its saved file as a FileRef
# in the run result. This presigns a short-lived GET URL for that object so the
# browser can download it directly from storage.
@router.get("/{workflow_id}/download/{node_id}")
async def download_output(
    workflow_id: str,
    node_id: str,
    request: Request,
    db: Session = Depends(get_db),
    store: ObjectStore = Depends(get_object_store),
):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    # Resolve (and cache) the terminal result, then pull this node's output. A
    # sink's output is now a dict of named fields; find the FileRef-shaped one.
    status = await _resolve_status(handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID)
    fields = (status.get("result") or {}).get(node_id)
    file_ref = next(
        (v for v in fields.values() if isinstance(v, dict) and "key" in v and "filename" in v),
        None,
    ) if isinstance(fields, dict) else None
    if file_ref is None:
        raise HTTPException(status_code=404, detail=f"No downloadable file output for node '{node_id}'")

    # The object may have expired (2-day lifecycle rule) even though the result
    # still references it — surface that cleanly instead of a broken URL.
    if store.stat(file_ref["key"]) is None:
        raise HTTPException(status_code=410, detail="Output file has expired and is no longer available")

    url = store.presign_get(file_ref["key"], file_ref.get("filename", "download"))
    return {"url": url}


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
    status = await _resolve_status(handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID)
    return {
        "workflow_id": run.workflow_id,
        "graph_id": run.graph_id,
        "status": status,        # dict: {phase, pending, completed, message, …}
    }


# --- pause (soft) ---
@router.post("/{workflow_id}/pause")
async def pause_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GraphExecutor.pause)
    return {"paused": True}


# --- force pause ---
@router.post("/{workflow_id}/force-pause")
async def force_pause_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GraphExecutor.force_pause)
    return {"force_paused": True}


# --- resume ---
@router.post("/{workflow_id}/resume")
async def resume_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).signal(GraphExecutor.resume)
    return {"resumed": True}


# --- cancel ---
@router.post("/{workflow_id}/cancel")
async def cancel_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await _get_client(request).get_workflow_handle(workflow_id).cancel()
    return {"cancelled": True}


# --- terminate (forceful) ---
# Unlike cancel (cooperative), terminate kills the workflow execution on
# Temporal immediately. Used when clearing a still-running run so it doesn't
# keep executing in the background. Already-finished workflows are treated as a
# no-op so clearing a completed run never errors.
@router.post("/{workflow_id}/terminate")
async def terminate_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    try:
        await _get_client(request).get_workflow_handle(workflow_id).terminate(
            reason="Terminated from UI (Clear status while running)"
        )
    except RPCError as e:
        # Workflow already closed (completed/failed/terminated) → nothing to do.
        if "already completed" in str(e).lower() or e.status == RPCStatusCode.NOT_FOUND:
            return {"terminated": False, "reason": "already closed"}
        raise
    return {"terminated": True}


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

    # 2. enforce "only when the node is actually asking" — resolve live status
    #    first. _resolve_status handles worker-down (503) / query timeout, and a
    #    terminal workflow simply yields no awaiting_input → 409 below.
    status = await _resolve_status(handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID)
    awaiting = status.get("awaiting_input", {})          # {node_id: incoming_payload}
    if body.node_id not in awaiting:
        raise HTTPException(
            status_code=409,
            detail=f"Node '{body.node_id}' is not awaiting input "
                   f"(currently asking: {list(awaiting)})",
        )

    # 3. deliver the value to the workflow — same signal mechanism as pause/resume
    await handle.signal(GraphExecutor.provide_input, args=[body.node_id, body.value])
    return {"provided": True, "node_id": body.node_id}
