'''
Main workflow 
'''


from temporalio import workflow
from datetime import timedelta
import asyncio
from pydantic import ValidationError
from temporalio.workflow import ParentClosePolicy, ChildWorkflowHandle
from temporalio.exceptions import ActivityError, CancelledError, ApplicationError
from temporalio.common import RetryPolicy
from collections import deque

with workflow.unsafe.imports_passed_through():
    from ..core.graph_def import GraphDef
    from ..core.node import NodeDef
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files
    from ..activities.get_subgraph import get_subgraph
    from ..nodes.registry import resolve
    from ..nodes.loop import BaseLoopNode, BaseFolderLoop
    from ..nodes.user import BaseUserNode
    from ..nodes.sink import BaseSinkNode
    from ..nodes.file import BaseFileNode
    from ..nodes.subgraph import BaseSubgraphNode
    from ..schemas.file_schema import FolderRef
    from . import subgraph_executor
    from ..core.subgraph_def import SubgraphDef

@workflow.defn
class GraphExecutor:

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
        self._awaiting: dict[str, deque[dict]] = {} # node_id -> queue of incoming input payload; only present while a node is actively asking
        self.MAX_ATTEMPTS=3
        self._final_msg_to_user: dict[str, dict] = {} # sink id -> its named-field output dict (subgraph-internal sinks prefixed by the subgraph node id)
        self._sink_node_ids: set[str] = set()
        self._needs_file_cleanup=False
        self._subgraph_node_ids: set[str] = set()
        self._required_ports: dict[str, set[str]] = {}
        self._child_handles: dict[str, ChildWorkflowHandle] = {}  # node_id -> child handle,
        self._child_tasks: set[asyncio.Task] = set()  # tasks that are children, not activities
        self._run_id: str = ""  # root run id; passed to node_runner so file_keygen scopes intermediates to the whole run
        self._updated_folder_ref: dict[str, FolderRef] = {}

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
            # node_id -> {incoming, node_type}: the FULL envelope the frontend needs.
            # node_type is the (inner) user node's type, which the modal uses to build
            # the form — for a subgraph-internal node the canvas node is the wrapper
            # (no config fields), so dropping node_type left the form empty.
            "awaiting_input": {
                node_id: {"incoming": queue[0]["incoming"], "node_type": queue[0]["node_type"]}
                for node_id, queue in self._awaiting.items()
            },
        }
    
    def is_loop_node(self, node_id:str):
        return node_id in self._loop_node_ids
    
    def is_input_node(self, node_id:str):
        return node_id in self._user_input_ids

    def is_sink_node(self, node_id:str):
        return node_id in self._sink_node_ids
    
    def is_subgraph_node(self, node_id:str):
        return node_id in self._subgraph_node_ids

    def initialize_all_dicts(self, graph_def: GraphDef):
        self._loop_node_ids : set[str] = {
            l_node_id for l_node_id, l_node_def in graph_def.nodes.items()
            if issubclass(resolve(l_node_def.type), BaseLoopNode)
        }

        self._user_input_ids : set[str] = {
            u_node_id for u_node_id, u_node_def in graph_def.nodes.items()
            if issubclass(resolve(u_node_def.type), BaseUserNode)
        }

        self._sink_node_ids : set[str] = {
            s_node_id for s_node_id, s_node_def in graph_def.nodes.items()
            if issubclass(resolve(s_node_def.type), BaseSinkNode)
        }

        self._subgraph_node_ids: set[str] = {
            s_node_id for s_node_id, s_node_def in graph_def.nodes.items()
            if issubclass(resolve(s_node_def.type), BaseSubgraphNode)
        }

        for id in self._loop_node_ids:
            self._loop_run_count[id] = 0 # new loop count is returned by the node loop execute tuple

        for l_node_id, l_node_def in graph_def.nodes.items():
            if issubclass(resolve(l_node_def.type), BaseFileNode): # files are saved only if there is an intial file trigger
                self._needs_file_cleanup = True
                break

        # A subgraph may write intermediates into the shared runs/{root_id}/ prefix
        # even if the root graph has no file node. Only the root cleans up (children
        # no-op their cleanup), so clean whenever subgraphs are present.
        if self._subgraph_node_ids:
            self._needs_file_cleanup = True


    async def _await_input(self, node_def, inputs):
        # The frontend submits this node's runtime config via the provide_input
        # signal; we re-validate every submission against the node's config_schema.
        # An invalid submission is *consumed and rejected*, and the node keeps
        # awaiting — its awaiting payload is updated to the rejected value so the UI
        # (and tests) can see what was refused — until a fresh, valid submission
        # arrives. Only after MAX_ATTEMPTS *distinct* invalid submissions does the
        # workflow fail with a non-retryable UserInputInvalid error.
        schema = resolve(node_def.type).contract.config_schema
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

        return await workflow.execute_activity(
            node_runner,
            args=[node_def, inputs.get(node_def.id, {}), self._run_id],  # upstream input for v1_user_multiplier; {} for the trigger
            start_to_close_timeout=timedelta(seconds=30),
            retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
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
        schema = resolve(node_def.type).contract.config_schema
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
        
    async def _await_child(self, handle) -> dict:
        # A ChildWorkflowHandle is awaitable but NOT a coroutine, so it can't be passed
        # straight to asyncio.create_task. Wrapping the await lets the child run as a
        # concurrent task and lets cancellation propagate into the child.
        return await handle

    async def _cleanup_files(self) -> None:
        if not self._needs_file_cleanup:
            return None
        try:
            await workflow.execute_activity(
                cleanup_run_files,
                args=[workflow.info().workflow_id],
                start_to_close_timeout=timedelta(seconds=30),
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except Exception:
            # Best-effort: leftover intermediates are reaped by the 2-day ILM rule.
            # Never flip a run's outcome or mask the real error on cleanup failure.
            workflow.logger.warning("run-file cleanup failed; relying on bucket expiry")


    @workflow.run
    async def run(self, graph_def: GraphDef, user_id: str) -> dict:
        self._run_id = workflow.info().workflow_id  # this IS the root run; children inherit it for file scoping
        self.initialize_all_dicts(graph_def)

        previous_subgraphs: dict[str, SubgraphDef] = {}

        ready: list[NodeDef] = []
        inputs: dict[str, dict] = {}
        for trigger in graph_def.find_triggers():
            inputs[trigger.id] = {} # initially set as {} as triggers needs no input

        for node_id, node_def in graph_def.nodes.items():
            if node_id in self._subgraph_node_ids:
                subgraph_id = graph_def.nodes[node_id].config["subgraph_id"]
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
        # (triggers have no required ports, so inputs[trigger.id]={} satisfies them).
        # Without this seeding the while loop below never starts → 0 nodes run.
        for node_id, data in inputs.items():
            if self._required_ports[node_id].issubset(data):
                ready.append(graph_def.nodes[node_id])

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
                                subgraph_executor.SubgraphExecutor.run,
                                args=[previous_subgraphs[node_def.config["subgraph_id"]],
                                    inputs[node_def.id], previous_subgraphs, user_id, node_def.id],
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
                            queue = self._awaiting.setdefault(node_def.id, deque()) # if queue does not exists make a new one
                            queue.append({"incoming": inputs.get(node_def.id, {}), "node_type": node_def.type}) # this contains the input from the node in child workflow, to print to frontend
                            # no need to awaiting the node to be in fornt of queu, as it always is
                            task = asyncio.create_task(
                                self._await_input(node_def, inputs)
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
                                       if t not in done and t not in self._child_tasks] # child tasks are not canceled directly
                    for task in tasks_to_cancel:
                        task.cancel()
                    # Drain the cancelled tasks. With return_exceptions=True, each
                    # child's CancelledError — whether an activity (ActivityError
                    # whose cause is CancelledError) or the _await_input coroutine
                    # (raw asyncio.CancelledError) — comes back as a *result* and is
                    # swallowed here. A cancellation of run() itself (i.e. a
                    # workflow-level cancel) is NOT captured by gather and propagates
                    # out → the workflow ends CANCELED. This is what distinguishes
                    # "we cancelled this child for force-pause" from "we are being
                    # cancelled"; task.cancelled() can't, since we cancelled them.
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

                await workflow.sleep(timedelta(seconds=1)) # TODO: remove this for production, used for easier debugging 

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
                        if issubclass(resolve(node_def.type), BaseFolderLoop):
                            run_count, update_index, updated_file_ref, output = output

                            if update_index >=0 and updated_file_ref is not None: # add the 
                                self._updated_folder_ref[node_def.id].files[update_index] = updated_file_ref

                        else:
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

                    next_node_ids = graph_def.next_node_ids(node_id=node_def.id) # slot name is first key of output, then get to_port,
                    for to_node_id in next_node_ids: # list of nodes that use output from the current node, need to map output
                        key_map = graph_def.slot_port_map(from_node_id=node_def.id, to_node_id=to_node_id)
                        input_ = {key_map.get(k, k): v for k, v in output.items() if k in key_map} # this utmatically filter for only the output that is input od the to_node
                        
                        if not input_: # prevents concurrent loops
                            continue
                        
                        # merges new partial input with some input partially filled out previously   
                        next_node_def = graph_def.nodes[to_node_id] 

                        # checks that input dictionary contains all the necessary keys
                        # each key is a port, and each port has an input schema
                        # input schema is not checked, but if it is incomplete will throw a ValidationError in node_runner
                        inputs[to_node_id] = inputs.get(to_node_id, {}) | input_ # still still needed for both when loop gets called yby previous loop node
                        
                        if self.is_loop_node(to_node_id):
                            if "loop" not in inputs[to_node_id]: # with succrent set up no need to check for "start" in inputs[to_node_id], as it always is
                                self._loop_run_count[to_node_id] = 0
                                if issubclass(resolve(next_node_def.type), BaseFolderLoop):
                                    self._updated_folder_ref[to_node_id] = FolderRef.model_validate(inputs[to_node_id]["start"])
                            if issubclass(resolve(next_node_def.type), BaseFolderLoop) and self._loop_run_count[to_node_id] > 0:
                                inputs[to_node_id]["start"] = self._updated_folder_ref[to_node_id].model_dump() # if BaseFolderLoop seed the changed FolderRef with new FileRef
                                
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

        return self._final_msg_to_user