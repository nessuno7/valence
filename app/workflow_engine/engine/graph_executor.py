'''
Main workflow 
'''


from temporalio import workflow
from datetime import timedelta
import asyncio
from pydantic import ValidationError
from temporalio.exceptions import ApplicationError
from temporalio.common import RetryPolicy
from collections import deque

with workflow.unsafe.imports_passed_through():
    from ..core.graphs.graph_def import GraphDef
    from ..core.binding import default_binding_pool
    from ..core.node import NodeDef
    from ..dev.nodes.map.reference import SubgraphReferenceNode
    from ..activities.node_runner import node_runner
    from . import subgraph_executor
    from ..core.graphs.subgraph_def import SubgraphDef
    from .base_executor import BaseExecutor
    from .input_class.executor_input import BaseExecutorInput
    from ..activities.node_runner_input import RunnerInput
    from ..nodes.registry import _registry
    from ..nodes.materialize import build_node



@workflow.defn
class GraphExecutor(BaseExecutor):

    def __init__(self):
        super().__init__()
    
    def _set_awaiting_input(self) -> dict:
        return {
            node_id: {"incoming": queue[0]["incoming"], "node_type": queue[0]["node_type"]}
            for node_id, queue in self._awaiting.items()
        }


    async def _await_input(self, node_def, inputs):
        # The frontend submits this node's runtime config via the provide_input
        # signal; we re-validate every submission against the node's config_schema.
        # An invalid submission is *consumed and rejected*, and the node keeps
        # awaiting — its awaiting payload is updated to the rejected value so the UI
        # (and tests) can see what was refused — until a fresh, valid submission
        # arrives. Only after MAX_ATTEMPTS *distinct* invalid submissions does the
        # workflow fail with a non-retryable UserInputInvalid error.
        # Dev nodes resolve to a live class; user nodes are frozen spec dicts whose
        # contract/schemas are just names — materialize them the same way node_runner
        # does (build_node) so .contract.config_schema is a real, validatable model.
        node_spec, contract_slice, schema_slice = self._node_slice(node_def)
        if node_def.type in _registry:
            schema = self.resolve(node_def.type).contract.config_schema
        else:
            schema = build_node(node_def.type, node_spec, contract_slice, schema_slice).contract.config_schema

        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            # Wait for a fresh submission each attempt; pop so the next loop blocks
            # until the user actually resubmits (never re-checks the same value).
            await workflow.wait_condition(lambda: node_def.id in self._provided_inputs)
            config = self._provided_inputs.pop(node_def.id)
            try:
                schema.model_validate(config)
                break  # valid → fall through and run the node
            except ValidationError as e:
                if attempt >= self.MAX_ATTEMPTS:
                    self._awaiting.pop(node_def.id, None)
                    raise ApplicationError(
                        f"User input for node '{node_def.id}' invalid after {self.MAX_ATTEMPTS} attempts",
                        node_def.id, str(e),
                        type="UserInputInvalid",
                        non_retryable=True,
                    ) from e
                # Keep asking: surface the rejected value, wait for a new submission.
                self._awaiting[node_def.id][0]["incoming"] = config

        self._awaiting[node_def.id].popleft() # the queue moves on to the next one
        if not self._awaiting[node_def.id]:  # no more queued requests for this node → drop the key
            del self._awaiting[node_def.id]  # (else status()'s queue[0] hits an empty deque → IndexError)

        node_def.update_config(config) # user input config that has just been validated
        payload = RunnerInput(
            node_def=node_def,
            input = inputs.get(node_def.id, {}),
            node=node_spec,
            contract=contract_slice,
            schemas=schema_slice,
            extra_bindings = self._graph_global_resources,
            run_id=self._run_id,
            user_id=self._user_id,
        )
        return await workflow.execute_activity(
            node_runner,
            arg=payload,  # upstream input for v1_user_input_multiplier; {} for the trigger
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
        )
    
    async def _start_input_node(self, inputs: dict, node_def:NodeDef):
        queue = self._awaiting.setdefault(node_def.id, deque()) # if queue does not exists make a new one
        queue.append({"incoming": inputs.get(node_def.id, {}), "node_type": node_def.type}) # this contains the input from the node in child workflow, to print to frontend
        # no need to awaiting the node to be in fornt of queu, as it always is
        return asyncio.create_task(
            self._await_input(node_def, inputs)
        )

    @workflow.signal
    async def provide_input(self, node_id: str, user_input: dict):
        if node_id in self._awaiting:
            self._provided_inputs[node_id] = user_input 
    
    async def _await_subgraph_input(self, node_def: NodeDef, subgraph_id: str, root_node_id: str):
        # Centralised validation for a user-input node living inside a subgraph
        # (child workflow). The child relays the request up here via the
        # subgraph_input signal and simply blocks; we run the SAME retry loop as
        # _await_input so the 3-attempt budget is enforced ONCE, at the root — it is
        # NOT multiplied per nesting level (the child must never run its own loop,
        # otherwise a subgraph input would allow MAX_ATTEMPTS² tries). Once a valid
        # config is collected we signal it back down to the child.

        if node_def.type in _registry:
            schema = self.resolve(node_def.type).contract.config_schema
        else:
            # User node: materialize the frozen spec (build_node, as in node_runner)
            # to get a real config_schema model instead of the raw schema name.
            node_spec, contract_slice, schema_slice = self._node_slice(node_def)
            schema = build_node(node_def.type, node_spec, contract_slice, schema_slice).contract.config_schema

        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            await workflow.wait_condition(lambda: root_node_id in self._provided_inputs)
            config = self._provided_inputs.pop(root_node_id)
            try:
                schema.model_validate(config)
                break
            except ValidationError as e:
                if attempt >= self.MAX_ATTEMPTS:
                    self._awaiting[root_node_id].popleft()
                    raise ApplicationError(
                        f"User input for node '{root_node_id}' invalid after {self.MAX_ATTEMPTS} attempts",
                        root_node_id, str(e),
                        type="UserInputInvalid",
                        non_retryable=True,
                    ) from e
                self._awaiting[root_node_id][0]["incoming"] = config

        self._awaiting[root_node_id].popleft() # the queue moves on to the next one
        if not self._awaiting[root_node_id]:  # no more queued requests → drop the key
            del self._awaiting[root_node_id] # (else status()'s queue[0] hits an empty deque → IndexError)

        handle = workflow.get_external_workflow_handle_for(
            subgraph_executor.SubgraphExecutor.run,          # binds the workflow type
            subgraph_id,
        )
        await handle.signal(subgraph_executor.SubgraphExecutor.provide_input, args=[node_def.id, config]) # singal back to the workflow the new config

    @workflow.signal
    async def subgraph_input(self, unique_node_def: NodeDef, inputs, subgraph_id: str, root_node_id: str):
        queue = self._awaiting.setdefault(root_node_id, deque()) # if queue does not exists make a new one
        queue.append({"incoming": inputs, "node_type": unique_node_def.type, "child_node_id": unique_node_def.id}) # this contains the input from the node in child workflow, to print to frontend
        await workflow.wait_condition(lambda: self._awaiting[root_node_id][0]["child_node_id"] == unique_node_def.id) # wait until the input is hot
        await self._await_subgraph_input(unique_node_def, subgraph_id, root_node_id) # incoming inpt guaranteed to be for this unique_node_def 

    def _initialize_fields(self, w_input: BaseExecutorInput):
        self._user_id = w_input.user_id

    
    async def _initialize_inputs(self, inputs: dict[str, dict], graph_def: GraphDef):
        # Inject the platform store as the fallback "store" binding, then let any
        # explicit graph-level resource of the same alias override it. Not persisted
        # (built here at run start), so it always tracks .env. Subgraphs inherit it
        # via all_bindings, so this single injection covers the whole tree.
        # NOTE: all default bindings are seeded here (single source of truth in core.binding)
        self._graph_global_resources = default_binding_pool(graph_def.resources)

        self._run_id = workflow.info().workflow_id  # this IS the root run; children inherit it for file scoping
        self._initialize_all_dicts(graph_def)


        for trigger in graph_def.find_triggers():
            inputs[trigger.id] = {} # initially set as {} as triggers needs no input

        for node_id, node_def in graph_def.nodes.items():
            if node_id in self._subgraph_node_ids:
                self._required_ports[node_id] = set(self._subgraphs_dict[graph_def.nodes[node_id].config["subgraph_id"]].mapping.internal_input_mapping.keys())
            elif issubclass(self.resolve(node_def.type), SubgraphReferenceNode):
                # prefetch the referenced subgraph into _previous_subgraphs
                self._required_ports[node_id] = set()  # the ref node is a trigger (no input ports); without this _populate_triggers KeyErrors
            else:
                if node_def.type in _registry:
                    self._required_ports[node_id] = set(self.resolve(node_def.type).contract.input_ports.keys())
                else:
                    self._required_ports[node_id] = set(self.contracts[self.nodes[node_def.type]["contract"]]["input_ports"].keys())


    def _populate_triggers(self, ready, inputs, graph_def):
        for node_id, data in inputs.items():
            if self._required_ports[node_id].issubset(data):
                ready.append(graph_def.nodes[node_id])

    def _set_workflow_output(self):
        return self._final_msg_to_user

    @workflow.run
    async def run(self, workflow_input: BaseExecutorInput) -> dict:
        # Thin entry point — the shared scheduling loop lives in BaseExecutor;
        # this class customises it only through the hooks overridden above.
        return await self._run_impl(workflow_input)