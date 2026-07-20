'''
Final strucutre should loook like this

@activity.defn
async def run_node_activity(payload.node_def: NodeDef, input: dict) -> dict:
    node_type = Nodedef.type
    config    = node_def.config

    node_class = resolve(node_type)       # look up from registry
    node       = node_class()
    return await node.execute(inputs, config)
'''

import asyncio
import inspect

from temporalio import activity, workflow
from temporalio.exceptions import ApplicationError
from pydantic import ValidationError


'''
This is the @acitvity.defn function that walks through all nodes of the graph:
in v1 only linear graphs are used (no branches)
1- find trigger
2- excute trigger and call to next node
3- loop until reach a sink

(int the end v1 already implemented gates and mergers)
'''


with workflow.unsafe.imports_passed_through():
    from botocore.exceptions import ClientError
    from ..core.node import NodeDef
    from ..dev.nodes.core.loop import BaseLoopNode
    from .node_runner_input import RunnerInput
    from ..nodes.registry import _registry, resolve as dev_resolve
    from ..nodes.materialize import build_node

@activity.defn
async def node_runner(payload: RunnerInput): #input dict should have already been normalized, it will also be checked in runner
    # Temporal serializes arguments to JSON between the workflow and the activity
    # makes sure node_def is correct in case you pass in dict insetad of NodeDef obejct
    if isinstance(payload.node_def, dict):
        payload.node_def = NodeDef.model_validate(payload.node_def)

    # Dev nodes resolve to their canonical registered class; user nodes are rebuilt
    # from the frozen per-node spec (type + contract + schema closure) shipped in the
    # payload — never the DB, so the run stays pinned to its start-time snapshot.
    is_dev = payload.node_def.type in _registry
    if is_dev:
        node_class = dev_resolve(payload.node_def.type)
    else:
        node_class = build_node(payload.node_def.type, payload.node, payload.contract, payload.schemas)
    node = node_class() # instantiating a new object of the node class


    # The ROOT run id (same for every nested subgraph) — file_keygen uses it to
    # scope intermediates under one prefix the root cleans up once.
    node._run_id = payload.run_id
    node._user_id = payload.user_id          # so get_resources() can scope the resolver
    node._bindings = payload.extra_bindings | payload.node_def.bindings

    execute_kwargs = {"inputs": payload.input, "configs": payload.node_def.config}
    if issubclass(node_class, BaseLoopNode):
        execute_kwargs["run_count"] = payload.loop_count
    # Only user nodes run the base type's code-driven execute (which takes code_submission);
    # dev nodes override execute without that param, so pass the snippet only for user nodes
    # whose base type needs code (the LLM family sets requires_code=False → skipped).
    if not is_dev and node_class.requires_code:
        execute_kwargs["code_submission"] = payload.node.get("code_submission")

    try:
        # Threading is centralised here so no node has to remember asyncio.to_thread:
        # an `async def execute` is awaited on the worker's event loop (right for I/O-
        # bound nodes like the LLM node); a plain `def execute` is offloaded to a
        # thread so its blocking/CPU work (boto3, pandas, a sync DB driver) never
        # stalls the loop and the concurrent node activities sharing it.
        if inspect.iscoroutinefunction(node.execute):
            return await node.execute(**execute_kwargs)
        return await asyncio.to_thread(node.execute, **execute_kwargs)

    except ValidationError as e:
        # ValidationError is deterministic — retrying won't fix it, so fail immediately
        raise ApplicationError(
            f"Node '{payload.node_def.id}' ({payload.node_def.type}): {e}",
            non_retryable=True,
        ) from e

    except ClientError as e:
        # A missing object won't appear on retry — fail fast. Other storage errors
        # (throttling, transient 5xx) are left to propagate so Temporal can retry.
        code = e.response.get("Error", {}).get("Code")
        if code in ("NoSuchKey", "NoSuchBucket", "404"):
            raise ApplicationError(
                f"Node '{payload.node_def.id}' ({payload.node_def.type}): object not found in storage ({code})",
                non_retryable=True,
            ) from e
        raise