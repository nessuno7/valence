'''
Final strucutre should loook like this

@activity.defn
async def run_node_activity(node_def: NodeDef, input: dict) -> dict:
    node_type = Nodedef.type
    config    = node_def.config

    node_class = resolve(node_type)       # look up from registry
    node       = node_class()
    return await node.execute(inputs, config)
'''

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
    from ..nodes.registry import resolve
    from .. import nodes  # triggers all @register_node decorators
    from ..nodes.loop import BaseLoopNode

@activity.defn
async def node_runner(node_def: NodeDef, input: dict, run_id: str = None, loop_count: int = None): #input dict should have already been normalized, it will also be checked in runner
    # Temporal serializes arguments to JSON between the workflow and the activity
    # makes sure node_def is correct in case you pass in dict insetad of NodeDef obejct
    if isinstance(node_def, dict):
        node_def = NodeDef.model_validate(node_def)

    node_class = resolve(node_def.type) # finds the node class that was saved in the registry by calling @register_node()
    node = node_class() # instantiating a new object of the node class
    # The ROOT run id (same for every nested subgraph) — file_keygen uses it to
    # scope intermediates under one prefix the root cleans up once.
    node._run_id = run_id

    try:
        if issubclass(node_class, BaseLoopNode):
            return await node.execute(inputs=input, configs=node_def.config, run_count = loop_count)
        else:
            return await node.execute(inputs=input, configs=node_def.config)

    except ValidationError as e:
        # ValidationError is deterministic — retrying won't fix it, so fail immediately
        raise ApplicationError(
            f"Node '{node_def.id}' ({node_def.type}): {e}",
            non_retryable=True,
        ) from e

    except ClientError as e:
        # A missing object won't appear on retry — fail fast. Other storage errors
        # (throttling, transient 5xx) are left to propagate so Temporal can retry.
        code = e.response.get("Error", {}).get("Code")
        if code in ("NoSuchKey", "NoSuchBucket", "404"):
            raise ApplicationError(
                f"Node '{node_def.id}' ({node_def.type}): object not found in storage ({code})",
                non_retryable=True,
            ) from e
        raise