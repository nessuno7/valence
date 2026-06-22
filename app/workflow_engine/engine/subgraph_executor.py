'''
Main workflow 
'''

from temporalio import workflow
from datetime import timedelta
import asyncio
from pydantic import ValidationError
from temporalio.exceptions import ActivityError, CancelledError, ApplicationError
from temporalio.common import RetryPolicy
from temporalio.workflow import ChildWorkflowHandle, ParentClosePolicy

with workflow.unsafe.imports_passed_through():
    from ..core.subgraph_def import SubgraphDef
    from ..core.node import NodeDef
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files
    from ..nodes.registry import resolve
    from ..nodes.loop import BaseLoopNode
    from ..nodes.user import BaseUserNode
    from ..nodes.sink import BaseSinkNode
    from ..nodes.file import BaseFileNode
    from ..nodes.subgraph import BaseSubgraphNode
    from ..activities.get_subgraph import get_subgraph

@workflow.defn
class SubgraphExecutor:

    def __init__(self):
        self._soft_paused = False
        self._force_paused = False
        self._completed_tasks = 0
        self._pending: dict[asyncio.Task, NodeDef] = {} # running tasks → their node
        self._completed_node_ids: set[str] = set() # list of completed node ids
        self._loop_run_count : dict[str, int] = {} # maps loop node id to its run count
        self._loop_node_ids : set[str] = set()
        self._user_input_ids: set[str] = set()
        self._provided_inputs: dict = {}
        self._awaiting: dict[str, dict] = {} # node_id -> incoming input payload; only present while a node is actively asking
        self.MAX_ATTEMPTS=3
        self._final_msg_to_user: dict[str, dict] = {} # sink id -> its named-field output dict (subgraph-internal sinks prefixed by the subgraph node id)
        self._sink_node_ids: set[str] = set()
        self._needs_file_cleanup=False
        self._subgraph_node_ids = set() # TODO: ADD TO EXECUTRO.PY AS WELL
        self._required_ports: dict[str, set[str]] = {}
        self._workflow_output: dict[str, dict] = {} # output, output_slot name (node_id.slot), dict actual output
        self._child_handles: dict[str, ChildWorkflowHandle] = {}  # node_id -> child handle,
        self._child_tasks: set[asyncio.Task] = set()  # tasks that are children, not activities
        self._run_id: str = ""  # the ROOT run id (shared by all nested workflows) for file scoping

    @workflow.query
    def completed_tasks(self):
        return self._completed_tasks
    
    @workflow.signal
    async def resume(self):
        self._soft_paused= False
        self._force_paused = False
        await asyncio.gather(*(h.signal("resume")
                           for h in self._child_handles.values()))

    @workflow.signal
    async def pause(self):
        self._soft_paused= True
        await asyncio.gather(*(h.signal("pause")
                           for h in self._child_handles.values()))

    @workflow.signal
    async def force_pause(self):
        self._force_paused = True
        await asyncio.gather(*(h.signal("force_pause")
                           for h in self._child_handles.values()))
    
    @workflow.query
    def status(self):
        # Structured response: 'phase' is the machine-readable state (consumed
        # by the API/frontend state machine), `message` is the human string
        # (shown in the UI). `pending`/`completed` are exposed directly so
        # callers don't have to parse them out of the message.
        # Terminal states (completed/failed/cancelled/…) are NOT reported here —
        # the router derives those from Temporal's execution status (describe()/
        # result()). This query only describes a *live* workflow, so it only ever
        # returns running/paused phases.
        n_pending = len(self._pending)
        if self._force_paused:
            phase = "force_paused"
            message = f"FORCE PAUSED — {self._completed_tasks} tasks completed, {n_pending} cancelled"
        elif self._soft_paused and n_pending > 0:
            phase = "soft_pausing"
            message = f"SOFT PAUSING — waiting for {n_pending} in-flight task(s) to finish"
        elif self._soft_paused:
            phase = "soft_paused"
            message = f"SOFT PAUSED — {self._completed_tasks} tasks completed"
        else:
            phase = "running"
            message = f"RUNNING — {n_pending} in flight, {self._completed_tasks} completed"
        return {
            "phase": phase,
            "pending": n_pending,
            "completed": self._completed_tasks,
            # Per-node id lists for the canvas tinting (sorted so JSON output
            # is deterministic; sets aren't JSON-serializable directly).
            "pending_nodes": sorted(nd.id for nd in self._pending.values()),
            "completed_nodes": sorted(self._completed_node_ids),
            "message": message,
            "awaiting_input": self._awaiting, # {node_id: incoming_payload} for nodes currently awaiting user input
        }
    
    def is_loop_node(self, node_id:str):
        return node_id in self._loop_node_ids
    
    def is_input_node(self, node_id:str):
        return node_id in self._user_input_ids

    def is_sink_node(self, node_id:str):
        return node_id in self._sink_node_ids
    
    def is_subgraph_node(self, node_id:str):
        return node_id in self._subgraph_node_ids
    
    def initialize_all_dicts(self, subgraph_def: SubgraphDef):
        self._loop_node_ids : set[str] = {
            l_node_id for l_node_id, l_node_def in subgraph_def.nodes.items()
            if issubclass(resolve(l_node_def.type), BaseLoopNode)
        }

        self._user_input_ids : set[str] = {
            u_node_id for u_node_id, u_node_def in subgraph_def.nodes.items()
            if issubclass(resolve(u_node_def.type), BaseUserNode)
        }

        self._sink_node_ids : set[str] = {
            s_node_id for s_node_id, s_node_def in subgraph_def.nodes.items()
            if issubclass(resolve(s_node_def.type), BaseSinkNode)
        }

        self._subgraph_node_ids: set[str] = {
            s_node_id for s_node_id, s_node_def in subgraph_def.nodes.items()
            if issubclass(resolve(s_node_def.type), BaseSubgraphNode)
        }

        for id in self._loop_node_ids:
            self._loop_run_count[id] = 0 # new loop count is returned by the node loop execute tuple

        for l_node_id, l_node_def in subgraph_def.nodes.items(): # add all other types of file nodes
            if issubclass(resolve(l_node_def.type), BaseFileNode): # files are saved only if there is an intial file trigger
                self._needs_file_cleanup = True
                break
     
    async def _await_input(self, node_def, inputs, root_node_id):
        root = workflow.info().root
                            
        unique_node_def = node_def.model_copy(update={"id": f"{workflow.info().workflow_id}.{node_def.id}"})
        handle = workflow.get_external_workflow_handle(root.workflow_id, run_id=root.run_id)
        await handle.signal("subgraph_input", args=[unique_node_def, self._awaiting[node_def.id], workflow.info().workflow_id, root_node_id])
        await workflow.wait_condition(lambda: node_def.id in self._provided_inputs)
        
        self._awaiting.pop(node_def.id)
        config = self._provided_inputs.pop(node_def.id)
        node_def.update_config(config) 

        return await workflow.execute_activity(
            node_runner,
            args=[node_def, inputs.get(node_def.id, {}), self._run_id], # upstream input for v1_user_multiplier; {} for the trigger
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
        )

    @workflow.signal
    async def provide_input(self, extended_node_id: str, user_input: dict):
        _, node_id = extended_node_id.rsplit(".", 1) # receives the global unique node id from root worker, turns it back into local node id
        if node_id in self._awaiting:
            self._provided_inputs[node_id] = user_input
    
    async def _await_child(self, handle) -> dict:
        # A ChildWorkflowHandle is awaitable but NOT a coroutine, so it can't be passed
        # straight to asyncio.create_task. Wrapping the await lets the child run as a
        # concurrent task and lets cancellation propagate into the child.
        return await handle

    async def _cleanup_files(self) -> None:
        # No-op in subgraph (child) workflows. All intermediates — including ones a
        # child produces that flow out to a parent node — live under the shared
        # runs/{root_id}/ prefix and are cleaned ONCE by the root when the whole run
        # ends. A child must NOT delete them on its own completion, or a parent sink
        # reading a child-produced file would hit NoSuchKey. Kept as a method so the
        # run() call sites stay identical to the root executor.
        return None


    @workflow.run
    async def run(
                self,
                subgraph_def: SubgraphDef,
                subgraph_inputs: dict,
                previous_subgraphs: dict[str, SubgraphDef],
                user_id: str,
                root_node_id:str
            ) -> dict[str, dict]:
        # The root run id (same at every nesting level) scopes file intermediates;
        # fall back to own id if somehow run without a parent.
        root = workflow.info().root
        self._run_id = root.workflow_id if root else workflow.info().workflow_id
        self.initialize_all_dicts(subgraph_def)

        ready: list[NodeDef] = []
        inputs: dict[str, dict] = {}
        for trigger in subgraph_def.find_triggers():
            inputs[trigger.id] = {} # initially set as {} as triggers needs no input

        for port, data in subgraph_inputs.items(): # ort will be in the form: "node_id.port"
            input_key = subgraph_def.mapping.internal_input_mapping[port] #  input_key.port, just gives the port
            inputs[input_key.node_id] = inputs.get(input_key.node_id, {}) | {input_key.port: data}
        
        for node_id, node_def in subgraph_def.nodes.items():
            if node_id in self._subgraph_node_ids:
                subgraph_id = subgraph_def.nodes[node_id].config["subgraph_id"]
                if subgraph_id in previous_subgraphs:
                    mapping = previous_subgraphs[subgraph_id].mapping
                else:
                    raw = await workflow.execute_activity(
                        get_subgraph, args=[subgraph_id, user_id],
                        start_to_close_timeout=timedelta(seconds=10),
                    )
                    nested = SubgraphDef.model_validate(raw)
                    previous_subgraphs[subgraph_id] = nested # saving newly fetched SubgraphDef with mapping to dict
                    mapping = nested.mapping
                self._required_ports[node_id] = set(mapping.internal_input_mapping.keys())
            else:
                self._required_ports[node_id] = set(resolve(node_def.type).contract.input_ports.keys())


        # appends all nodes whose inputs are complete to the ready list
        for node_id, data in inputs.items():
            if self._required_ports[node_id].issubset(data): 
                ready.append(subgraph_def.nodes[node_id]) # ready is list of NodeDef
            elif self.is_loop_node(node_id):
                if "start" in inputs[node_id]: # if start port is in input then loop can start
                    ready.append(subgraph_def.nodes[node_id]) 

        # async task execution (no need for topological search of DAG):
        # 1- each node_runner wrapped in asyncio task
        # all tasks that can run are wrapped singulalry in asyncio tasks
        # 2- they get trasnferred to pedning dict
        # 3- wait until one task finishes (async.wait)
        # 4- process the output, and see which otehr tasks can be run, append them to ready
        # 5- loop as long as there are ready or pending tasks
        try:
            while ready or self._pending: # check that there ar some tasks running or waiting to run
                # soft pause: wait for all in-flight tasks to finish before holding
                if self._soft_paused and not self._pending:
                    await workflow.wait_condition(lambda: not self._soft_paused)

                if not self._soft_paused:   
                    for node_def in ready:
                        if self.is_subgraph_node(node_def.id):
                            handle = await workflow.start_child_workflow(
                                SubgraphExecutor.run,
                                args=[previous_subgraphs[node_def.config["subgraph_id"]],
                                    inputs[node_def.id], previous_subgraphs, user_id, root_node_id],
                                id=f"sub-{workflow.uuid4()}",
                                parent_close_policy=ParentClosePolicy.REQUEST_CANCEL,   # A: tree tears down cleanly if I close
                            )
                            self._child_handles[node_def.id] = handle
                            task = asyncio.create_task(self._await_child(handle))
                            self._child_tasks.add(task)
                            self._pending[task] = node_def
                        elif  self.is_loop_node(node_def.id):
                            task = asyncio.create_task(
                                workflow.execute_activity(
                                    node_runner,
                                    args=[node_def, inputs[node_def.id], self._run_id, self._loop_run_count[node_def.id]],
                                    start_to_close_timeout=timedelta(seconds=30),
                                    retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
                                )
                            )
                        elif self.is_input_node(node_def.id):
                            self._awaiting[node_def.id] = inputs.get(node_def.id, {}) # this is the current inputs at node to show to frontend
                            task = asyncio.create_task(
                                self._await_input(node_def, inputs, root_node_id)
                            )
                        else:
                            task = asyncio.create_task(
                                workflow.execute_activity(
                                    node_runner,
                                    args=[node_def, inputs[node_def.id], self._run_id],
                                    start_to_close_timeout=timedelta(seconds=30),
                                    retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
                                )
                            )
                        self._pending[task] = node_def # all started tasks are saved in pending

                    ready = []

                # wait until either a task finishes or until force puase is triggered
                pause_task = asyncio.ensure_future(workflow.wait_condition(lambda: self._force_paused))
                done, _ = await workflow.wait(
                    [*self._pending.keys(), pause_task],
                    return_when=asyncio.FIRST_COMPLETED,
                )

                # force pause error handling
                if pause_task in done:
                    tasks_to_cancel = [t for t in self._pending
                                       if t not in done and t not in self._child_tasks] # child tasks are already frce paused throughy the handle
                    for task in tasks_to_cancel:
                        task.cancel()
                    results = await asyncio.gather(*tasks_to_cancel, return_exceptions=True)
                    for task, res in zip(tasks_to_cancel, results):
                        if isinstance(res, BaseException):
                            is_cancel = isinstance(res, asyncio.CancelledError) or (
                                isinstance(res, ActivityError)
                                and isinstance(res.__cause__, CancelledError)
                            )
                            if not is_cancel:
                                raise res  # genuine failure during the drain → fail the workflow
                        # Cancelled-during-force-pause: re-queue so it runs next batch after resume.
                        ready.append(self._pending[task])
                    self._pending.clear()
                    await workflow.wait_condition(lambda: not self._force_paused)
                else:
                    pause_task.cancel()
                    try:
                        await pause_task
                    except (asyncio.CancelledError, Exception): # when cancelling the pause task we don't care at all what errors it might have
                        pass

                await workflow.sleep(timedelta(seconds=2)) # TODO: remove this for production, used for easier debugging 

                for task in done:
                    node_def = self._pending.pop(task, None)
                    if node_def is None:
                        continue # skips whole iteration if key has been popped already
                    try:
                        output = task.result()
                    except ActivityError as e:
                        raise ApplicationError(
                            f"Node '{node_def.id}' failed after retries",
                            node_def.id, str(e.cause) if e.cause else str(e),
                            type="NodeExecutionFailed",
                            non_retryable=True,
                        ) from e
                        
                    if self.is_loop_node(node_def.id): # unpakcing the output in case the node is a loop node
                        run_count, output = output                      # unpack tuple
                        self._loop_run_count[node_def.id] = run_count
                        inputs[node_def.id].pop('loop', None) # every time the loop node is clalled its loop condition gets 
                        # deleted and only the "start" slot remains filled
                        # this allows loop to hot restart from the beginning of the loop
                    elif self.is_sink_node(node_def.id):
                        self._final_msg_to_user[node_def.id] = output # sink returns its named-field output dict
                    elif self.is_subgraph_node(node_def.id):
                        previous_subgraphs = previous_subgraphs | output["updated_subgraph_list"] # delete this if the subgraph lists ebcomes too big (all args < 2MB)
                        # Surface the child's sink outputs, prefixed by this subgraph
                        # node id so internal sinks still show (and stay distinct)
                        # rather than nesting the child's whole message dict.
                        for inner_id, fields in output["message"].items():
                            self._final_msg_to_user[f"{node_def.id}.{inner_id}"] = fields
                        output = output["output"]
                        self._child_handles.pop(node_def.id, None)
                        self._child_tasks.discard(task)

                    self._completed_tasks += 1
                    self._completed_node_ids.add(node_def.id)

                    next_node_ids = subgraph_def.next_node_ids(node_id=node_def.id) # slot name is first key of output, then get to_port,
                    
                    # TODO: check if tthis node's output are part of the workflows output
                    # current node defintion: node_def
                    # loop through the slots of subgraph_def
                    # use subgraph_def.mapping[f"node_id.slot"] to find the Output key
                    # double check that node_id = outpu_key.node_di, same with slot
                    # add wrkflow_output[f"node_id.slot"] = 
                    for slot in output:
                        slot_name = f"{node_def.id}.{slot}"
                        if slot_name in subgraph_def.mapping.internal_output_mapping: # TODO, remove OutpyutKey, and make it a set
                            self._workflow_output[slot_name] = output[slot]

                    for to_node_id in next_node_ids: # list of nodes that use output from the current node, need to map output
                        key_map = subgraph_def.slot_port_map(from_node_id=node_def.id, to_node_id=to_node_id)
                        input_ = {key_map.get(k, k): v for k, v in output.items() if k in key_map} # this utmatically filter for only the output that is input od the to_node
                        
                        if not input_: # prevents concurrent loops
                            continue
                        
                        # merges new partial input with some input partially filled out previously   
                        next_node_def = subgraph_def.nodes[to_node_id] 

                        # checks that input dictionary contains all the necessary keys
                        # each key is a port, and each port has an input schema
                        # input schema is not checked, but if it is incomplete will throw a ValidationError in node_runner
                        inputs[to_node_id] = inputs.get(to_node_id, {}) | input_ # still still needed for both when loop gets called yby previous loop node
                        
                        if self.is_loop_node(to_node_id):
                            if "loop" not in inputs[to_node_id]: # with succrent set up no need to check for "start" in inputs[to_node_id], as it always is
                                self._loop_run_count[to_node_id] = 0
                            ready.append(next_node_def)
                            self._completed_node_ids.discard(next_node_def.id)
                        else:
                            if self._required_ports[to_node_id].issubset(inputs[to_node_id]): 
                                ready.append(next_node_def)
                                self._completed_node_ids.discard(next_node_def.id)
        except asyncio.CancelledError:
            await asyncio.shield(self._cleanup_files())   # shielded: survives the pending cancel
            raise
        except ApplicationError:
            await self._cleanup_files()                   # failed: clean then propagate (stays FAILED)
            raise
        
        await self._cleanup_files()   # completed: clean before returning

        """ TODO: this workflow output will require a dict with:
        {
            "output": dict[str, dict]
            "message": self._final_msg_to_user_
            "update_subgraph_list". previous_subgraphs
        }
        """

        return_dict = {
            "output": self._workflow_output,
            "message": self._final_msg_to_user,
            "updated_subgraph_list": previous_subgraphs
        }

        return return_dict