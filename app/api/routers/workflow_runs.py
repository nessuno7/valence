# trigger, pause, resume, status
import uuid
from datetime import timedelta
from pydantic import BaseModel, ValidationError
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.service import RPCError, RPCStatusCode
from temporalio.client import WorkflowExecutionStatus, WorkflowFailureError
from functools import partial
import json
from fastapi.responses import StreamingResponse
from temporalio.api.enums.v1 import EventType
from app.db.session import SessionLocal

from app.db.session import get_db
from app.db.repositories import workflow_runs
from app.db.repositories import child_runs
from app.db.repositories import graphs as graphs_repo
from app.db.repositories import subgraphs as subgraphs_repo
from app.api.deps import MOCK_USER_ID
from app.core.security import decrypt, verify_webhook_signature
from app.workflow_engine.core.graphs.graph_def import GraphDef
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from app.workflow_engine.engine.graph_executor import GraphExecutor
from app.workflow_engine.engine.input_class.executor_input import BaseExecutorInput
from app.workflow_engine.builders.graphs.graph_builder import GraphBuilder, Err, OkGraph
from app.workflow_engine.builders.file_seeding import seed_graph, SeedError
from app.workflow_engine.dev.nodes.core.external_input import BaseExternalInputNode
from app.workflow_engine.dev.nodes.file.file import BaseFileNode
from app.workflow_engine.bindings.registry import ref_exists
from app.workflow_engine.bindings.cloud_store import get_graph_store
from app.workflow_engine.core.binding import default_binding_pool
from app.workflow_engine.nodes.materialize import (
    build_nodes_dict,
    get_nodes_dict,
    UnknownNodeTypeError,
)
from app.db.repositories.contracts import get_contract_dict
from app.db.repositories.schemas import get_schemas_dict
from app.workflow_engine.builders.schema_builder import SchemaBuilder as Sb
from app.workflow_engine.schemas.registry import schema_registry
from app.workflow_engine.contracts.registry import contract_registry
from app.workflow_engine.nodes.registry import registry
from app.workflow_engine.activities.node_runner_input import RunnerInput
from app.workflow_engine.engine.input_class.executor_input import SubgraphExecutorInput

router = APIRouter(prefix="/runs", tags=["runs"])

TASK_QUEUE = "graph-executor"
NAMESPACE = "default"


def _get_client(request: Request):
    return request.app.state.temporal


async def _check_worker_running(client) -> bool:
    resp = await client.workflow_service.describe_task_queue(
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
_TRANSIENT_QUERY_CODES = frozenset(
    {
        RPCStatusCode.DEADLINE_EXCEEDED,
        RPCStatusCode.UNAVAILABLE,
        RPCStatusCode.INTERNAL,
        RPCStatusCode.UNKNOWN,
        RPCStatusCode.CANCELLED,
    }
)


async def _query_status(handle) -> dict | None:
    # status() now returns {phase, pending, completed, message} — single
    # round trip, no need for the separate completed_tasks query.
    try:
        return await handle.query(
            GraphExecutor.status, rpc_timeout=timedelta(seconds=5)
        )
    except RPCError as e:
        if e.status in _TRANSIENT_QUERY_CODES:
            return None
        raise


def _terminal_payload(
    phase: str, message: str, failed_node: str | None = None, result=None
) -> dict:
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
        "result": result,
    }


def _status_from_db(run) -> dict:
    return _terminal_payload(
        run.status, run.error_message or run.status.upper(), run.failed_node, run.result
    )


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
            return _terminal_payload(
                "failed", "FAILED"
            )  # defensive: FAILED should raise
        except WorkflowFailureError as e:
            cause = e.cause  # ApplicationError proxy: .type, .details, .message
            details = list(getattr(cause, "details", None) or [])
            failed_node = details[0] if details else None
            message = (
                details[1]
                if len(details) > 1
                else getattr(cause, "message", str(cause))
            )
            err_type = getattr(cause, "type", None)
            return _terminal_payload(
                "failed", f"{err_type}: {message}" if err_type else message, failed_node
            )
    # CONTINUED_AS_NEW or anything unexpected
    return _terminal_payload("failed", f"Unexpected workflow status: {status_enum}")


async def _resolve_status(
    handle, client, db, *, workflow_id: str, user_id: str
) -> dict:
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


def recursive_schema(db, schema_name, def_schemas, schemas_dict):
    # schema_name may be a bare name OR a container spec (e.g. Collection[IntBox]);
    # normalise to the leaf model name (dev/user contracts feed us either shape).
    is_model, schema_name = Sb.is_base_model(spec=schema_name, errors=[])
    if not is_model:  # scalar / container-of-scalar → nothing to collect
        return
    if (
        schema_name in schema_registry or schema_name in def_schemas
    ):  # dev schema, or already collected (also breaks cycles)
        return
    schema = schemas_dict.get(schema_name, None)
    if schema is None:
        raise HTTPException(
            status_code=422,
            detail=f"Schema '{schema_name}' referenced by the graph's contracts no longer exists "
            f"(deleted after validation, or a contract points at a name that isn't a user schema)",
        )

    def_schemas[schema_name] = schema
    for field in schema.values():
        recursive_schema(
            db, field, def_schemas, schemas_dict
        )  # raw spec; normalised on re-entry


# --- trigger a run ---
class StartRunBody(BaseModel):
    external_inputs: dict[str, dict] = {}


@router.post("/", status_code=201)
async def start_run(
    graph_id: str,
    request: Request,
    body: StartRunBody | None = None,
    db: Session = Depends(get_db),
):
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        raise HTTPException(status_code=404, detail="Graph not found")

    # A webhook-triggered run (one carrying external_inputs) must prove it holds the
    # graph's secret via an HMAC signature over the raw body. Runs with no external_inputs
    # (the normal UI-triggered path) are unaffected. No stored secret → reject: never seed
    # attacker-supplied payloads on the strength of a guessable graph_id.
    if body is not None and body.external_inputs:
        raw = (
            await request.body()
        )  # FastAPI caches the body; safe to read after it was parsed
        stored = graph_row.webhook_secret
        if stored is None or not verify_webhook_signature(
            decrypt(stored), raw, request.headers.get("X-Signature")
        ):
            raise HTTPException(
                status_code=403, detail="Invalid or missing webhook signature"
            )

    graph_def = GraphDef(
        nodes=graph_row.nodes, edges=graph_row.edges, resources=graph_row.resources
    )

    # Seed/stage against THIS graph's store (default or the user's override), so inputs
    # land in the same store the nodes will read/write.
    store = get_graph_store(graph_row.resources, MOCK_USER_ID)

    node_catalog = build_nodes_dict(db, user_id=MOCK_USER_ID)
    db_node_dict = get_nodes_dict(db, user_id=MOCK_USER_ID)
    db_schemas_dict = get_schemas_dict(db, user_id=MOCK_USER_ID)
    db_contract_dict = get_contract_dict(db, user_id=MOCK_USER_ID)

    b = GraphBuilder(
        func=partial(subgraphs_repo.get_subgraph_def, db, MOCK_USER_ID),
        ref_check_func=partial(ref_exists, db=db, user_id=MOCK_USER_ID),
        user_nodes_dict=node_catalog,
    )
    b._nodes = graph_def.nodes
    b._edges = graph_def.edges
    b._bindings = default_binding_pool(
        graph_def.resources
    )  # inject platform defaults, mirroring the runtime executor + save-time validation
    result = b.validate_with_errors()
    errors = []
    subgraph_dict: dict[str, SubgraphDef] = {}
    match result:
        case Err(err):
            errors = err
        case OkGraph(all_subgraphs, all_nodes):
            subgraph_dict = all_subgraphs
            nodes_dict = all_nodes

            if body is not None:
                for node_id, config_payload in body.external_inputs.items():
                    node_def = graph_def.nodes.get(node_id, None)
                    if node_def is None:
                        errors.append(
                            f"external_inputs: node '{node_id}' does not exist in this graph"
                        )
                        continue
                    node_cls = all_nodes[node_def.type]
                    # BaseFileNode/BaseFolderNode are also BaseExternalInputNode, but they
                    # must go through the presigned-upload flow (cloud_files -> seed_graph)
                    # so the FileRef is server-verified, not client-supplied — a client-sent
                    # FileRef would let a caller point `key` at any object in the bucket.
                    if not issubclass(node_cls, BaseExternalInputNode) or issubclass(
                        node_cls, BaseFileNode
                    ):
                        errors.append(
                            f"external_inputs: node '{node_id}' ({node_def.type}) does not accept a webhook payload "
                            f"— use the file upload endpoints for file/folder input nodes"
                        )
                        continue
                    try:
                        validated = node_cls.contract.config_schema.model_validate(
                            config_payload
                        )
                    except ValidationError as e:
                        errors.append(
                            f"external_inputs: node '{node_id}' ({node_def.type}) payload invalid — "
                            f"{'; '.join(err['msg'] for err in e.errors())}"
                        )
                    else:
                        node_def.update_config(validated.model_dump())
            try:
                seed_graph(
                    db=db,
                    client=store,
                    graph_def=graph_def,
                    graph_id=graph_id,
                    user_id=MOCK_USER_ID,
                    nodes_dict=nodes_dict,
                )
            except SeedError as e:
                errors.append(str(e))
            except UnknownNodeTypeError as e:
                raise HTTPException(status_code=422, detail=f"Unknown node type: '{e}'")

            # Seed every (transitively-nested) subgraph up front, so file/folder/cloud-sink
            # nodes inside subgraphs get their config injected before the run starts — the
            # executor receives these same (mutated) defs via subgraph_dict. Each subgraph is
            # seeded against its OWN effective store (its baked-in resources).
            for sub_id, sub_def in subgraph_dict.items():
                try:
                    seed_graph(
                        db=db,
                        client=get_graph_store(sub_def.resources, MOCK_USER_ID),
                        graph_def=sub_def,
                        graph_id=sub_id,
                        nodes_dict=nodes_dict,
                        user_id=MOCK_USER_ID,
                    )
                except SeedError as e:
                    errors.append(str(e))
                except UnknownNodeTypeError as e:
                    raise HTTPException(
                        status_code=422, detail=f"Unknown node type: '{e}'"
                    )
    if errors:
        raise HTTPException(
            status_code=422,
            detail={"error": "Graph structure is invalid", "validation_errors": errors},
        )

    def_nodes: dict[
        str, dict[str, str]
    ] = {}  # dict[name, {"type":str, "contract":str, "code_submission":str}]
    def_contracts: dict[
        str, dict
    ] = {}  # dict[name, {"input_ports": dict[port, schema], "output_slots": dict[slot,schema], "config_schema": schema}]
    def_schemas: dict[
        str, dict
    ] = {}  # dict[name, fields], where fields dict[field, type], adn type can be a nested schema

    for node_name in nodes_dict:
        if node_name in registry:
            continue
        node_row = db_node_dict.get(node_name, None)
        if node_row is None:
            raise HTTPException(
                status_code=422,
                detail=f"Node '{node_name}' referenced by the graph no longer exists "
                f"(deleted after validation)",
            )

        contract_name = node_row["contract"]
        def_nodes[node_name] = {
            "type": node_row["type"],
            "contract": contract_name,
            "code_submission": node_row["code_submission"],
            "binding_kinds": node_row["binding_kinds"],
            "dev": node_row["dev"],
        }

        if contract_name in contract_registry:
            continue
        def_contract = db_contract_dict.get(contract_name, None)
        if def_contract is None:
            raise HTTPException(
                status_code=422,
                detail=f"Contract '{contract_name}' referenced by node '{node_name}' no longer exists "
                f"(deleted after validation, or the node points at a name that isn't a user contract)",
            )

        def_contracts[contract_name] = {
            "input_ports": def_contract["input_ports"],
            "output_slots": def_contract["output_slots"],
            "config_schema": def_contract["config_schema"],
        }

        for schema_name in def_contract["input_ports"].values():
            recursive_schema(
                db,
                schema_name=schema_name,
                def_schemas=def_schemas,
                schemas_dict=db_schemas_dict,
            )
        for schema_name in def_contract["output_slots"].values():
            recursive_schema(
                db,
                schema_name=schema_name,
                def_schemas=def_schemas,
                schemas_dict=db_schemas_dict,
            )
        if def_contract["config_schema"]:
            recursive_schema(
                db,
                schema_name=def_contract["config_schema"],
                def_schemas=def_schemas,
                schemas_dict=db_schemas_dict,
            )

    workflow_id = f"run-{graph_id}-{uuid.uuid4()}"

    handle = await _get_client(request).start_workflow(
        GraphExecutor.run,
        BaseExecutorInput(
            graph_def=graph_def,
            user_id=MOCK_USER_ID,
            subgraph_dict=subgraph_dict,
            nodes_dict=def_nodes,
            contracts_dict=def_contracts,
            schemas_dict=def_schemas,
        ),
        id=workflow_id,
        task_queue=TASK_QUEUE,
        execution_timeout=timedelta(hours=1),
    )

    run = workflow_runs.save_run(
        db, workflow_id=handle.id, user_id=MOCK_USER_ID, graph_id=graph_id
    )
    return {"workflow_id": run.workflow_id, "graph_id": run.graph_id}


# --- list all runs for a graph ---
@router.get("/graph/{graph_id}")
def list_runs(graph_id: str, db: Session = Depends(get_db)):
    if graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id) is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    return workflow_runs.list_runs_for_graph(
        db, user_id=MOCK_USER_ID, graph_id=graph_id
    )


# --- clear run history for a graph ---
# Deletes every run row for the graph. Any still-open workflow is terminated
# first (best-effort) so removing its row doesn't orphan it on Temporal — once
# the row is gone, the API can no longer reach it to terminate.
@router.delete("/graph/{graph_id}")
async def clear_runs(graph_id: str, request: Request, db: Session = Depends(get_db)):
    if graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id) is None:
        raise HTTPException(status_code=404, detail="Graph not found")

    client = _get_client(request)
    runs = workflow_runs.list_runs_for_graph(
        db, user_id=MOCK_USER_ID, graph_id=graph_id
    )
    for run in runs:
        try:
            await client.get_workflow_handle(run.workflow_id).terminate(
                reason="Clear runs from UI"
            )
        except Exception:
            pass  # already closed / not found — fine, we're deleting it anyway

    deleted = workflow_runs.delete_runs_for_graph(
        db, user_id=MOCK_USER_ID, graph_id=graph_id
    )
    return {"deleted": deleted}


# --- get status from Temporal ---
@router.get("/{workflow_id}/status")
async def get_run_status(
    workflow_id: str, request: Request, db: Session = Depends(get_db)
):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    return await _resolve_status(
        handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID
    )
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
):
    run = workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")

    # Presign against the run's graph store (default or the user's override) — where
    # the sink actually wrote the output.
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=run.graph_id)
    if graph_row is None:
        raise HTTPException(status_code=404, detail="Graph not found")
    store = get_graph_store(graph_row.resources, MOCK_USER_ID)

    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)
    # Resolve (and cache) the terminal result, then pull this node's output. A
    # sink's output is now a dict of named fields; find the FileRef-shaped one.
    status = await _resolve_status(
        handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID
    )
    fields = (status.get("result") or {}).get(node_id)
    file_ref = (
        next(
            (
                v
                for v in fields.values()
                if isinstance(v, dict) and "key" in v and "filename" in v
            ),
            None,
        )
        if isinstance(fields, dict)
        else None
    )
    if file_ref is None:
        raise HTTPException(
            status_code=404, detail=f"No downloadable file output for node '{node_id}'"
        )

    # The object may have expired (2-day lifecycle rule) even though the result
    # still references it — surface that cleanly instead of a broken URL.
    if store.stat(file_ref["key"]) is None:
        raise HTTPException(
            status_code=410, detail="Output file has expired and is no longer available"
        )

    url = store.presign_get(
        file_ref["key"],
        file_ref.get("filename", "download"),
        request_host=request.url.hostname,
    )
    return {"url": url}


# --- get Temporal event history ---
@router.get("/{workflow_id}/history")
async def get_run_history(
    workflow_id: str, request: Request, db: Session = Depends(get_db)
):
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
    status = await _resolve_status(
        handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID
    )
    return {
        "workflow_id": run.workflow_id,
        "graph_id": run.graph_id,
        "status": status,  # dict: {phase, pending, completed, message, …}
    }


# --- pause (soft) ---
@router.post("/{workflow_id}/pause")
async def pause_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await (
        _get_client(request)
        .get_workflow_handle(workflow_id)
        .signal(GraphExecutor.pause)
    )
    return {"paused": True}


# --- force pause ---
@router.post("/{workflow_id}/force-pause")
async def force_pause_run(
    workflow_id: str, request: Request, db: Session = Depends(get_db)
):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await (
        _get_client(request)
        .get_workflow_handle(workflow_id)
        .signal(GraphExecutor.force_pause)
    )
    return {"force_paused": True}


# --- resume ---
@router.post("/{workflow_id}/resume")
async def resume_run(workflow_id: str, request: Request, db: Session = Depends(get_db)):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    await (
        _get_client(request)
        .get_workflow_handle(workflow_id)
        .signal(GraphExecutor.resume)
    )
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
async def terminate_run(
    workflow_id: str, request: Request, db: Session = Depends(get_db)
):
    if workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id) is None:
        raise HTTPException(status_code=404, detail="Run not found")

    try:
        await (
            _get_client(request)
            .get_workflow_handle(workflow_id)
            .terminate(reason="Terminated from UI (Clear status while running)")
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
    value: dict  # the user's input == the node's runtime config, e.g. {"number": 7, "name": "x"} or {"condition": 3}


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
    status = await _resolve_status(
        handle, client, db, workflow_id=workflow_id, user_id=MOCK_USER_ID
    )
    awaiting = status.get("awaiting_input", {})  # {node_id: incoming_payload}
    if body.node_id not in awaiting:
        raise HTTPException(
            status_code=409,
            detail=f"Node '{body.node_id}' is not awaiting input "
            f"(currently asking: {list(awaiting)})",
        )

    # 3. deliver the value to the workflow — same signal mechanism as pause/resume
    await handle.signal(GraphExecutor.provide_input, args=[body.node_id, body.value])
    return {"provided": True, "node_id": body.node_id}


_NOISE_EVENTS = frozenset(
    {
        EventType.EVENT_TYPE_WORKFLOW_TASK_SCHEDULED,
        EventType.EVENT_TYPE_WORKFLOW_TASK_STARTED,
        EventType.EVENT_TYPE_WORKFLOW_TASK_COMPLETED,
    }
)

# Child-workflow terminal events → the status vocabulary shared with WorkflowRun,
# plus the snake_case attribute container each one carries (all expose
# .workflow_execution and .initiated_event_id).
_CHILD_TERMINAL = {
    EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_COMPLETED: (
        "completed",
        "child_workflow_execution_completed_event_attributes",
    ),
    EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_FAILED: (
        "failed",
        "child_workflow_execution_failed_event_attributes",
    ),
    EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_TIMED_OUT: (
        "timed_out",
        "child_workflow_execution_timed_out_event_attributes",
    ),
    EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_CANCELED: (
        "cancelled",
        "child_workflow_execution_canceled_event_attributes",
    ),
    EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_TERMINATED: (
        "terminated",
        "child_workflow_execution_terminated_event_attributes",
    ),
}

# Every event type that touches a ChildRun row — the loop opens a DB session only
# for these.
_CHILD_EVENTS = frozenset(
    {
        EventType.EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED,
        EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED,
    }
    | set(_CHILD_TERMINAL)
)


def _backfill_child(ev, scheduled, db, *, user_id, parent_id, root_id) -> None:
    """Populate/advance the ChildRun row for one child-workflow event, exactly as
    WorkflowRun caches terminal status. Idempotent — the stream replays history,
    so every event is observed at least once. The child_workflow_id (the PK) is
    carried directly on STARTED/terminal events, so those are plain updates; only
    INITIATED needs the decoded metadata _summarize stashed in `scheduled`."""
    et = ev.event_type
    if et == EventType.EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED:
        info = scheduled.get(ev.event_id)
        if not info or not info.get("subgraph_id"):
            return  # input didn't decode → don't write a half row
        child_runs.save_child_run(
            db,
            child_workflow_id=info["child_workflow_id"],
            user_id=user_id,
            subgraph_id=info["subgraph_id"],
            root_workflow_id=root_id,
            parent_workflow_id=parent_id,
            node_id=info["node_id"],
            item_index=info["item_index"],
        )
    elif et == EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED:
        a = ev.child_workflow_execution_started_event_attributes
        child_runs.set_child_run_id(
            db,
            child_workflow_id=a.workflow_execution.workflow_id,
            run_id=a.workflow_execution.run_id,
        )
    elif et in _CHILD_TERMINAL:
        status, attr = _CHILD_TERMINAL[et]
        a = getattr(ev, attr)
        msg = (
            a.failure.message
            if et == EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_FAILED
            else None
        )
        child_runs.set_child_status(
            db,
            child_workflow_id=a.workflow_execution.workflow_id,
            status=status,
            error_message=msg or None,
        )


# ----LOGGING (made by claude code)
def _summarize(ev, scheduled, client) -> str:
    # Friendly one-liner. Accessing a wrong-type attribute container returns an
    # empty proto (not an error), so the activity-type probe is safe on any event
    # and only fills in on the *scheduled* event that actually carries it.
    et = ev.event_type

    if et in _NOISE_EVENTS:
        return ""
    if et == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED:
        attrs = ev.activity_task_scheduled_event_attributes
        if attrs.activity_type.name == "cleanup_run_files":
            payloads_seq = attrs.input.payloads

            # Pass type hints matching the positional arguments of your activity
            decoded_values = client.data_converter.payload_converter.from_payloads(
                payloads_seq,
                type_hints=[str, str, str],  # workflow_id, store_id, user_id
            )

            # Unpack the list directly into named variables
            workflow_id, store_id, user_id = decoded_values

            scheduled[ev.event_id] = {
                "type": attrs.activity_type.name,
                "store_id": store_id,
            }
            return f"Cleanup queued (store '{store_id}')"

        if attrs.input and attrs.input.payloads:
            payload = attrs.input.payloads[0]

            # 2. Decode the payload directly into your RunnerInput model type
            runner_input: RunnerInput = (
                client.data_converter.payload_converter.from_payload(
                    payload, type_hint=RunnerInput
                )
            )
            scheduled[ev.event_id] = {
                "type": attrs.activity_type.name,
                "node_id": runner_input.node_def.id,
                "node_type": runner_input.node_def.type,
            }
        else:
            scheduled[ev.event_id] = {
                "type": attrs.activity_type.name,
                "node_id": attrs.activity_id,
                "node_type": "not found",
            }
        return f"Node '{scheduled[ev.event_id]['node_id']}' ({scheduled[ev.event_id]['node_type']}) queued"

    elif et == EventType.EVENT_TYPE_ACTIVITY_TASK_STARTED:
        a = ev.activity_task_started_event_attributes
        info = scheduled.get(a.scheduled_event_id, {})
        if info.get("type") == "cleanup_run_files":
            return f"Cleanup running (store '{info.get('store_id')}')"
        return f"Node '{info.get('node_id')}' ({info.get('node_type')}) running (attempt {a.attempt})"

    elif et == EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED:
        a = ev.activity_task_completed_event_attributes
        info = scheduled.get(a.scheduled_event_id, {})
        if info.get("type") == "cleanup_run_files":
            return f"Cleanup done (store '{info.get('store_id')}')"
        return f"Node '{info.get('node_id')}' ({info.get('node_type')}) done"

    elif et == EventType.EVENT_TYPE_ACTIVITY_TASK_FAILED:
        a = ev.activity_task_failed_event_attributes
        info = scheduled.get(a.scheduled_event_id, {})
        if info.get("type") == "cleanup_run_files":
            return f"Cleanup failed (store '{info.get('store_id')}'): {a.failure.message or 'unknown error'}"
        return f"Node '{info.get('node_id')}' ({info.get('node_type')}) failed: {a.failure.message or 'unknown error'}"

    elif et == EventType.EVENT_TYPE_START_CHILD_WORKFLOW_EXECUTION_INITIATED:
        a = ev.start_child_workflow_execution_initiated_event_attributes
        child_id = a.workflow_id
        node_id = subgraph_id = None
        if a.input and a.input.payloads:
            try:
                si: SubgraphExecutorInput = (
                    client.data_converter.payload_converter.from_payload(
                        a.input.payloads[0], type_hint=SubgraphExecutorInput
                    )
                )
                node_id, subgraph_id = si.graph_root_node_id, si.subgraph_id
            except Exception:
                pass
        # The fan-out index lives only in a map child's id ("map-<node>-<i>-<uuid>").
        # node_id may itself contain '-', so strip the known prefix before reading i.
        item_index = None
        if node_id and child_id.startswith("map-"):
            tail = child_id.removeprefix(f"map-{node_id}-").split("-", 1)[0]
            item_index = int(tail) if tail.isdigit() else None
        # Keyed by this event's own id — STARTED/terminal events reference it as
        # their initiated_event_id.
        scheduled[ev.event_id] = {
            "child_workflow_id": child_id,
            "subgraph_id": subgraph_id,
            "node_id": node_id,
            "item_index": item_index,
        }
        where = f"node '{node_id}'" if node_id else "subgraph"
        return f"Subgraph '{child_id}' queued ({where})"

    elif et == EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_STARTED:
        a = ev.child_workflow_execution_started_event_attributes
        info = scheduled.get(a.initiated_event_id, {})
        node = f" (node '{info['node_id']}')" if info.get("node_id") else ""
        return f"Subgraph '{a.workflow_execution.workflow_id}' running{node}"

    elif et in _CHILD_TERMINAL:
        status, attr = _CHILD_TERMINAL[et]
        a = getattr(ev, attr)
        info = scheduled.get(a.initiated_event_id, {})
        node = f" (node '{info['node_id']}')" if info.get("node_id") else ""
        base = f"Subgraph '{a.workflow_execution.workflow_id}'{node}"
        if et == EventType.EVENT_TYPE_CHILD_WORKFLOW_EXECUTION_FAILED:
            return f"{base} failed: {a.failure.message or 'unknown error'}"
        return f"{base} {status}"

    elif et == EventType.EVENT_TYPE_SIGNAL_EXTERNAL_WORKFLOW_EXECUTION_INITIATED:
        a = ev.signal_external_workflow_execution_initiated_event_attributes
        # Stash the name so the delivery event (SIGNALED) can echo it — that event
        # carries only the initiated_event_id, not the signal name itself.
        scheduled[ev.event_id] = {"signal_name": a.signal_name}
        return f"Signal '{a.signal_name}' → '{a.workflow_execution.workflow_id}'"

    elif et == EventType.EVENT_TYPE_EXTERNAL_WORKFLOW_EXECUTION_SIGNALED:
        a = ev.external_workflow_execution_signaled_event_attributes
        name = scheduled.get(a.initiated_event_id, {}).get("signal_name")
        tgt = a.workflow_execution.workflow_id
        return (
            f"Signal '{name}' delivered → '{tgt}'"
            if name
            else f"Signal delivered → '{tgt}'"
        )

    elif et == EventType.EVENT_TYPE_WORKFLOW_EXECUTION_SIGNALED:
        # Receiving side: this workflow got a signal. The name is carried directly.
        a = ev.workflow_execution_signaled_event_attributes
        return f"Received signal '{a.signal_name}'"

    kind = (
        EventType.Name(ev.event_type)
        .removeprefix("EVENT_TYPE_")
        .replace("_", " ")
        .lower()
    )
    act = ev.activity_task_scheduled_event_attributes.activity_type.name
    return f"{kind} — {act}" if act else kind


# --- stream Temporal event history live (SSE) ---
@router.get("/{workflow_id}/events/stream")
async def stream_run_events(workflow_id: str, request: Request):
    # Ownership + root resolution with a short-lived session, then release it — do
    # NOT hold a Depends(get_db) connection for the whole (possibly long) stream.
    # The streamed id is either a top-level run OR a known child (drill-down into a
    # nested subgraph); anything else is 404. A child row already carries the true
    # root, so grandchildren backfilled below inherit the correct root_workflow_id.
    with SessionLocal() as db:
        if (
            workflow_runs.get_run(db, user_id=MOCK_USER_ID, workflow_id=workflow_id)
            is not None
        ):
            root_id = workflow_id
        else:
            child = child_runs.get_child_run(
                db, user_id=MOCK_USER_ID, child_workflow_id=workflow_id
            )
            if child is None:
                raise HTTPException(status_code=404, detail="Run not found")
            root_id = child.root_workflow_id
    client = _get_client(request)
    handle = client.get_workflow_handle(workflow_id)

    async def gen():
        scheduled: dict[int, dict] = {}
        try:
            # wait_new_event=True follows a live run and yields new events as they
            # occur; once the workflow closes the server returns the final events
            # and the iterator ends. An already-terminal run just replays + ends.
            async for ev in handle.fetch_history_events(wait_new_event=True):
                summary = _summarize(
                    ev, scheduled, client
                )  # if summary == "" the frontend hides the log in simple view
                # Backfill the ChildRun cache for child-workflow events. Short-lived
                # session per event — never hold a connection across the stream.
                if ev.event_type in _CHILD_EVENTS:
                    with SessionLocal() as db:
                        _backfill_child(
                            ev,
                            scheduled,
                            db,
                            user_id=MOCK_USER_ID,
                            parent_id=workflow_id,
                            root_id=root_id,
                        )
                payload = {
                    "event_id": ev.event_id,
                    "event_time": ev.event_time.ToDatetime().isoformat()
                    if ev.event_time
                    else None,
                    "event_type": EventType.Name(ev.event_type),
                    "summary": summary,
                    "raw": str(ev),  # Raw view (full proto dump)
                }
                yield f"data: {json.dumps(payload)}\n\n"
        except Exception as e:  # worker gone / terminated mid-stream — don't 500
            yield f"event: error\ndata: {json.dumps({'message': str(e)})}\n\n"
        finally:
            yield "event: done\ndata: {}\n\n"

    return StreamingResponse(gen(), media_type="text/event-stream")
