'''
Main workflow 
'''

from temporalio import workflow
from datetime import timedelta
import asyncio
from temporalio.common import RetryPolicy
from temporalio.workflow import RootInfo

with workflow.unsafe.imports_passed_through():
    from ..core.graphs.subgraph_def import SubgraphDef
    from ..core.node import NodeDef
    from ..dev.nodes.map.reference import SubgraphReferenceNode
    from ..nodes.registry import registry
    from ..activities.node_runner import node_runner
    from .base_executor import BaseExecutor
    from .input_class.executor_input import SubgraphExecutorInput
    from ..activities.node_runner_input import RunnerInput

@workflow.defn
class SubgraphExecutor(BaseExecutor):

    def __init__(self):
        super().__init__()
        self.IS_SUBGRAPH = True  # child workflow: skip file cleanup (root owns it) + collect workflow output
        # SUBGRAPH EXTRA
        self._workflow_output: dict[str, dict] = {} # output, output_slot name (node_id.slot), dict actual output
        self._workflow_root: RootInfo
        self._subgraph_inputs: dict = {}
        self._graph_root_node_id:str

    def _set_awaiting_input(self) -> dict:
        return self._awaiting # {node_id: incoming_payload} for nodes currently awaiting user input
    
    async def _await_input(self, node_def, inputs):
        unique_node_def = node_def.model_copy(update={"id": f"{workflow.info().workflow_id}.{node_def.id}"})
        handle = workflow.get_external_workflow_handle(self._workflow_root.workflow_id, run_id=self._workflow_root.run_id)
        await handle.signal("subgraph_input", args=[unique_node_def, self._awaiting[node_def.id], workflow.info().workflow_id, self._graph_root_node_id])
        await workflow.wait_condition(lambda: node_def.id in self._provided_inputs)
        
        self._awaiting.pop(node_def.id)
        config = self._provided_inputs.pop(node_def.id)
        node_def.update_config(config) 

        node_spec, contract_slice, schema_slice = self._node_slice(node_def)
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
            arg=payload, # upstream input for v1_user_input_multiplier; {} for the trigger
            start_to_close_timeout=self.ACTIVITY_TIMEOUT,
            heartbeat_timeout=self.ACTIVITY_HEARTBEAT_TIMEOUT,
            retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
        )

    @workflow.signal
    async def provide_input(self, extended_node_id: str, user_input: dict):
        _, node_id = extended_node_id.rsplit(".", 1) # receives the global unique node id from self.root worker, turns it back into local node id
        if node_id in self._awaiting:
            self._provided_inputs[node_id] = user_input

    async def _initialize_inputs(self, inputs: dict[str, dict], graph_def: SubgraphDef):
        self._workflow_root = workflow.info().root
        self._run_id = self._workflow_root.workflow_id if self._workflow_root else workflow.info().workflow_id
        self._initialize_all_dicts(graph_def)

        # appends all nodes whose inputs are complete to the ready list
        for trigger in graph_def.find_triggers():
            inputs[trigger.id] = {} # initially set as {} as triggers needs no input

        for port, data in self._subgraph_inputs.items(): # ort will be in the form: "node_id.port"
            input_key = graph_def.mapping.internal_input_mapping[port] #  input_key.port, just gives the port
            inputs[input_key.node_id] = inputs.get(input_key.node_id, {}) | {input_key.port: data}
        
        for node_id, node_def in graph_def.nodes.items():
            if node_id in self._subgraph_node_ids:
                self._required_ports[node_id] = set(self._subgraphs_dict[graph_def.nodes[node_id].config["subgraph_id"]].mapping.internal_input_mapping.keys())
            elif issubclass(self.resolve(node_def.type), SubgraphReferenceNode):
                self._required_ports[node_id] = set()  # the ref node is a trigger (no input ports); without this _populate_triggers KeyErrors
            else:
                if node_def.type in registry:
                    self._required_ports[node_id] = set(self.resolve(node_def.type).contract.input_ports.keys())
                else:
                    self._required_ports[node_id] = set(self.contracts[self.nodes[node_def.type]["contract"]]["input_ports"].keys())

    def _populate_triggers(self, ready, inputs, graph_def):
        for node_id, data in inputs.items():
            if self._required_ports[node_id].issubset(data): 
                ready.append(graph_def.nodes[node_id]) # ready is list of NodeDef
            elif self.is_loop_node(node_id):
                if "start" in inputs[node_id]: # if start port is in input then loop can start
                    ready.append(graph_def.nodes[node_id]) 

    def _initialize_fields(self, w_input: SubgraphExecutorInput):
        self._subgraph_inputs    = w_input.subgraph_inputs
        self._user_id            = w_input.user_id
        self._graph_root_node_id = w_input.graph_root_node_id
        self._graph_global_resources = w_input.all_bindings

    async def _start_input_node(self, inputs: dict, node_def:NodeDef):
        self._awaiting[node_def.id] = inputs.get(node_def.id, {}) # this is the current inputs at node to show to frontend
        return asyncio.create_task(
            self._await_input(node_def, inputs)
        )
    
    def _set_workflow_output(self):
        return {
            "output": self._workflow_output,
            "message": self._final_msg_to_user,
        }

    @workflow.run
    async def run(self, workflow_input: SubgraphExecutorInput) -> dict[str, dict]:
        # Thin entry point — the shared scheduling loop lives in BaseExecutor;
        # this class customises it only through the hooks overridden above.
        return await self._run_impl(workflow_input)