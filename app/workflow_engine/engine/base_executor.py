'''
Main workflow 
'''


from temporalio import workflow
from datetime import timedelta
import asyncio
from temporalio.workflow import ParentClosePolicy, ChildWorkflowHandle
from temporalio.exceptions import ActivityError, CancelledError, ApplicationError
from temporalio.common import RetryPolicy
from abc import ABC, abstractmethod

with workflow.unsafe.imports_passed_through():
    from ..core.graphs.graph_def import GraphDef
    from ..core.node import NodeDef
    from ..activities.node_runner import node_runner
    from ..activities.file_cleanup import cleanup_run_files
    from ..dev.nodes.core.loop import BaseLoopNode
    from ..dev.nodes.special.user_input import BaseUserInputNode
    from ..dev.nodes.core.sink import BaseSinkNode
    from ..dev.nodes.special.subgraph import BaseSubgraphNode
    from ..dev.nodes.map.reference import SubgraphReferenceNode
    from ..dev.nodes.map.map import MapNode
    from ..core.graphs.subgraph_def import SubgraphDef
    from .input_class.executor_input import BaseExecutorInput, SubgraphExecutorInput
    from ..core.binding import ResourceRef, DEFAULT_S3_REF
    from ..activities.node_runner_input import RunnerInput
    from ..dev.nodes.base import BaseNode
    from ..nodes.registry import registry, resolve_type, resolve as dev_resolve
    from ..contracts.registry import contract_registry
    from ..schemas.registry import schema_registry
    from ..builders.schema_builder import SchemaBuilder

# NOTE: no @workflow.defn here — only the concrete subclasses are registered
# workflows. The single @workflow.run lives on run() below and is inherited.
class BaseExecutor(ABC):

    # Node-activity timeouts: heartbeats (see node_runner) detect a dead worker in
    # ~ACTIVITY_HEARTBEAT_TIMEOUT; start_to_close is only a runaway ceiling.
    ACTIVITY_TIMEOUT = timedelta(minutes=10)
    ACTIVITY_HEARTBEAT_TIMEOUT = timedelta(seconds=30)

    def __init__(self):
        # static data
        self.nodes: dict = {}
        self.schemas: dict= {}
        self.contracts:dict = {}

        self._schema_cache: dict = {}

        # QUERIES
        self._soft_paused = False
        self._force_paused = False
        self._completed_tasks = 0
        self._pending: dict[asyncio.Task, NodeDef] = {} # running tasks → their node
        self._completed_node_ids: set[str] = set() # list of completed node ids

        # LOOP
        self._loop_run_count : dict[str, int] = {} # maps loop node id to its run count
        self._loop_node_ids : set[str] = set()
        
        # USER INPUT
        self._user_input_ids: set[str] = set()
        self._provided_inputs: dict = {}
        self._awaiting: dict = {} #  just a dict (typed differently between graph and subgraph executor)
        self.MAX_ATTEMPTS=3
        
        # WORKFLOW OUTPUT
        self._final_msg_to_user: dict[str, dict] = {} # sink id -> its named-field output dict (subgraph-internal sinks prefixed by the subgraph node id)
        self._sink_node_ids: set[str] = set()

        #SUBGRAPHS
        self._subgraph_node_ids: set[str] = set()
        self._required_ports: dict[str, set[str]] = {}
        self._subgraphs_dict: dict[str, SubgraphDef] = {}
        self._child_handles: dict[str, ChildWorkflowHandle] = {}  # node_id -> child handle,
        self._child_tasks: set[asyncio.Task] = set()  # tasks that are children, not activities
        self._run_id: str = ""  # root run id; passed to node_runner so file_keygen scopes intermediates to the whole run
        self._user_id: str = ""
        self.IS_SUBGRAPH = False
        # Every distinct object store the run could have written intermediates to
        # (graph default + any node/subgraph 'store' override, whole tree). Root-only;
        # computed once in _initialize_all_dicts and swept by _cleanup_files.
        self._store_ids: list[str] = []

        # MAP NODE
        self._map_node_ids: set[str] = set()

        # resources
        self._graph_global_resources: dict[str, ResourceRef]


    def resolve(self, type_name: str) -> type[BaseNode]:
        # User nodes (exactly the keys of the frozen self.nodes) resolve to their dev
        # base type; everything else goes through dev_resolve, which handles both an
        # exact dev type and the "base_subgraph.{id}" prefix convention (via a "."
        # split). Names are unique across dev/user, so membership cleanly separates.
        if type_name in self.nodes:
            return resolve_type(type_name=self.nodes[type_name]["type"])
        return dev_resolve(type_name=type_name)

    def _schema_closure(self, contract_def: dict) -> dict:
        # This contract's transitive schema deps, pulled from the frozen self.schemas
        # (never the DB) so it stays deterministic/replay-safe. Dev schemas are
        # canonical — rebuilt from the registry in node_runner — so they're skipped.
        out: dict = {}
        def walk(spec):
            # spec may be a bare name OR a container spec (e.g. Collection[IntBox]);
            # normalise to the leaf model name before membership/lookup.
            is_model, name = SchemaBuilder.is_base_model(spec, [])
            if not is_model:  # scalar / container-of-scalar → nothing to collect
                return
            if name in schema_registry or name in out:
                return
            out[name] = self.schemas[name]
            for field_spec in self.schemas[name].values():
                walk(field_spec)  # raw spec; normalised on re-entry
        refs = (*contract_def["input_ports"].values(),
                *contract_def["output_slots"].values(),
                *([contract_def["config_schema"]] if contract_def["config_schema"] else []))
        for s in refs:
            walk(s)
        return out

    def _node_slice(self, node_def: NodeDef, prev_contracts: dict | None = None) -> tuple[dict, dict | None, dict]:
        # (node spec, contract def, schema closure) for RunnerInput. Dev nodes and dev
        # contracts ship nothing — node_runner rebuilds them from the static registries.
        if node_def.type in registry:
            return {}, None, {}
        if node_def.type in self.nodes:
            node = self.nodes[node_def.type]
            if node["contract"] in contract_registry:
                return node, None, {}
            if prev_contracts is not None and node["contract"] in prev_contracts:
                return node, None, {}
            contract_def = self.contracts[node["contract"]]
            closure = self._schema_cache.get(node["contract"])
            if closure is None:
                closure = self._schema_cache[node["contract"]] = self._schema_closure(contract_def)
            return node, contract_def, closure
        else:
            return {}, None, {}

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

    @abstractmethod
    def _set_awaiting_input(self) -> dict:
        ...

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
            "awaiting_input": self._set_awaiting_input(),
        }
    
    def is_loop_node(self, node_id:str):
        return node_id in self._loop_node_ids
    
    def is_input_node(self, node_id:str):
        return node_id in self._user_input_ids

    def is_sink_node(self, node_id:str):
        return node_id in self._sink_node_ids
    
    def is_subgraph_node(self, node_id:str):
        return node_id in self._subgraph_node_ids
    
    def is_map_node(self, node_id:str):
        return node_id in self._map_node_ids

    def _initialize_all_dicts(self, graph_def: GraphDef):
        # Single pass: resolve each node's type once, then classify against every
        # base class (independent checks — a type may match more than one).
        self._loop_node_ids: set[str] = set()
        self._user_input_ids: set[str] = set()
        self._sink_node_ids: set[str] = set()
        self._subgraph_node_ids: set[str] = set()
        self._map_node_ids: set[str] = set()
        for node_id, node_def in graph_def.nodes.items():
            cls = self.resolve(node_def.type)
            if issubclass(cls, BaseLoopNode):
                self._loop_node_ids.add(node_id)
            if issubclass(cls, BaseUserInputNode):
                self._user_input_ids.add(node_id)
            if issubclass(cls, BaseSinkNode):
                self._sink_node_ids.add(node_id)
            if issubclass(cls, BaseSubgraphNode):
                self._subgraph_node_ids.add(node_id)
            if issubclass(cls, MapNode):
                self._map_node_ids.add(node_id)

        for id in self._loop_node_ids:
            self._loop_run_count[id] = 0 # new loop count is returned by the node loop execute tuple

        if not self.IS_SUBGRAPH:
            self._store_ids = self._collect_store_ids(graph_def)

    def _collect_store_ids(self, graph_def: GraphDef) -> list[str]:
        # Union of every 'store' resource the run could resolve to: the graph default
        # (or graph-level override) plus any per-node or per-subgraph override, across
        # the WHOLE tree (self._subgraphs_dict is the fully-transitive set). A node's
        # effective store is always one of {node binding, subgraph resource, graph
        # global}, so this union is a superset — deleting a run-prefix in a store that
        # was never written to is a cheap no-op LIST. sorted(): the set iteration order
        # must be deterministic for Temporal replay (see _cleanup_files).
        alias = DEFAULT_S3_REF.alias
        ids = {self._graph_global_resources.get(alias, DEFAULT_S3_REF).id}
        def add_node_overrides(nodes: dict):
            for nd in nodes.values():
                ref = nd.bindings.get(alias)
                if ref is not None:
                    ids.add(ref.id)
        add_node_overrides(graph_def.nodes)
        for sub in self._subgraphs_dict.values():
            ref = sub.resources.get(alias)
            if ref is not None:
                ids.add(ref.id)
            add_node_overrides(sub.nodes)
        return sorted(ids)

    async def _cleanup_files(self):
        # Reap this run's intermediates from EVERY store it could have written to, not
        # just the graph default — a node or subgraph that overrides 'store' scatters
        # scratch files into other buckets that the single-store sweep used to leak
        # (the builder still WARNS on such overrides; this makes cleanup match reality).
        if self.IS_SUBGRAPH:
            return  # child executors never clean up: the root sweep covers the whole tree (shared run-id prefix)
        for store_id in self._store_ids:
            try:
                await workflow.execute_activity(
                    cleanup_run_files,
                    args=[workflow.info().workflow_id, store_id, self._user_id],
                    start_to_close_timeout=timedelta(seconds=30),
                    retry_policy=RetryPolicy(maximum_attempts=1),
                )
            except Exception:
                # Best-effort, per store: a dead credential row or one unreachable bucket
                # must not stop the sweep of the others. Leftovers are reaped by the 2-day
                # ILM rule. Never flip a run's outcome or mask the real error on cleanup.
                workflow.logger.warning(f"run-file cleanup failed for store '{store_id}'; relying on bucket expiry")

    @abstractmethod
    async def _await_input(self, node_def, inputs):
        ...

    @workflow.signal
    @abstractmethod
    async def provide_input(self, node_id: str, user_input: dict):
        ...

    async def _await_child(self, handle) -> dict:
        # A ChildWorkflowHandle is awaitable but NOT a coroutine, so it can't be passed
        # straight to asyncio.create_task. Wrapping the await lets the child run as a
        # concurrent task and lets cancellation propagate into the child.
        return await handle
    

    @abstractmethod
    async def _initialize_inputs(self):
        ...

    @abstractmethod
    def _populate_triggers(self):
        # appends all nodes whose inputs are complete to the ready list
        # (triggers have no required ports, so inputs[trigger.id]={} satisfies them).
        # Without this seeding the while loop below never starts → 0 nodes run.
        ...

    @abstractmethod
    def _initialize_fields(self, w_input):
        ...

    async def _start_subgraph(self, inputs: dict, node_def: NodeDef):
        # Lazy import to break the base ↔ subgraph_executor import cycle
        # (subgraph_executor subclasses BaseExecutor).
        from . import subgraph_executor
        node_subset, contract_subset, schema_subset = self.subsets_registering(self._subgraphs_dict[node_def.config["subgraph_id"]])

        child_workflow_input = SubgraphExecutorInput(
            graph_def = self._subgraphs_dict[node_def.config["subgraph_id"]],
            user_id=self._user_id,
            nodes_dict=node_subset,
            contracts_dict=contract_subset,
            schemas_dict=schema_subset,
            subgraph_inputs=inputs[node_def.id],
            subgraph_dict=self._subgraphs_dict,
            graph_root_node_id=node_def.id,
            all_bindings = self._graph_global_resources | self._subgraphs_dict[node_def.config["subgraph_id"]].resources | node_def.bindings, # dominance (low→high): global | subgraph-own | this node. .resources is own-only (build_subgraph), so the global layer is rebuilt here
            subgraph_id = node_def.config["subgraph_id"]
        )

        handle = await workflow.start_child_workflow(
            subgraph_executor.SubgraphExecutor.run,
            arg=child_workflow_input,
            id=f"sub-{workflow.uuid4()}",
            parent_close_policy=ParentClosePolicy.REQUEST_CANCEL,   # A: tree tears down cleanly if I close
        )
        self._child_handles[node_def.id] = handle
        task = asyncio.create_task(self._await_child(handle))
        self._child_tasks.add(task)
        self._pending[task] = node_def

        return task
    
    @abstractmethod
    async def _start_input_node(self, inputs: dict, node_def:NodeDef):
        ...

    def subsets_registering(self, subgraph_def, node_s:dict | None= None, contract_s:dict | None= None, schema_s:dict | None=None):
        node_subset = node_s if node_s is not None else {}
        contract_subset = contract_s if contract_s is not None else {}
        schema_subset = schema_s if schema_s is not None else {}

        for node_id, node_def in subgraph_def.nodes.items():
            # Only USER nodes (exactly the keys of self.nodes) carry a shippable
            # spec/contract/schema. Dev nodes AND subgraph/map/reference wrappers ship
            # nothing (node_runner rebuilds them / they never run as leaves) — their
            # types aren't in self.nodes, so they're skipped here and only recursed into.
            if node_def.type in self.nodes and node_def.type not in node_subset:
                node, contracts, schemas = self._node_slice(node_def, contract_subset)
                node_subset[node_def.type] = node
                if contracts is not None:
                    # _node_slice returns the bare contract_def; key it by name so
                    # contract_subset mirrors self.contracts ({contract_name: def}).
                    contract_subset[node["contract"]] = contracts
                schema_subset |= schemas

            # Descend statically: subgraph & reference nodes both hold their target in
            # config["subgraph_id"]. A MapNode's target is runtime-selected but always
            # comes from a SubgraphReferenceNode sibling in this same def, so walking
            # that sibling already slices the map's subgraph — no map handling needed.
            if issubclass(self.resolve(node_def.type), (BaseSubgraphNode, SubgraphReferenceNode)):
                sid = node_def.config["subgraph_id"]
                nested_sub_def = self._subgraphs_dict[sid]
                _, _, _ = self.subsets_registering(nested_sub_def, node_subset, contract_subset, schema_subset)


        return node_subset, contract_subset, schema_subset
    
    async def _start_map_node(self, inputs: dict, node_def: NodeDef): 
        from . import subgraph_executor
        coll        = inputs[node_def.id]["collection"]            # {"items": [...]}
        subgraph_id = inputs[node_def.id]["subgraph"]["subgraph_id"]
        sub_def     = self._subgraphs_dict[subgraph_id]
        in_key  = next(iter(sub_def.mapping.internal_input_mapping))    # the single boundary in-port
        out_key = next(iter(sub_def.mapping.internal_output_mapping))   # the single boundary out-slot

        handles: list[ChildWorkflowHandle] = []
        
        # dominance (low→high): global | subgraph-own | map node. sub_def.resources is
        # own-only (build_subgraph), so the global layer is rebuilt here; map node
        # bindings win, overriding defaults for the whole expanded processor.
        bindings = self._graph_global_resources | sub_def.resources | node_def.bindings

        node_subset, contract_subset, schema_subset = self.subsets_registering(sub_def)

        for i, item in enumerate(coll["items"]):
            handle = await workflow.start_child_workflow( # start all the handles
                subgraph_executor.SubgraphExecutor.run,
                arg=SubgraphExecutorInput(
                    graph_def=sub_def,
                    user_id=self._user_id,
                    nodes_dict= node_subset,
                    contracts_dict=contract_subset,
                    schemas_dict=schema_subset,
                    subgraph_inputs={in_key: item},     # feed ONE element (keyed by the boundary name)
                    subgraph_dict=self._subgraphs_dict,
                    graph_root_node_id=node_def.id,
                    all_bindings = bindings,
                    subgraph_id = subgraph_id
                ),
                id=f"map-{node_def.id}-{i}-{workflow.uuid4()}",
                parent_close_policy=ParentClosePolicy.REQUEST_CANCEL,
            )
            handles.append(handle)
            self._child_handles[f"{node_def.id}.{i}"] = handle # unique per-iteration id for pause/resume signals

        async def gather_and_recompose():
            results = await asyncio.gather(*(self._await_child(h) for h in handles)) # parallel + ordered
            items = []
            for i, r in enumerate(results):
                output = self._handle_subgraph_output(
                    output=r,
                    node_id=f"{node_def.id}.{i}",
                    task=None,
                )
                items.append(output[out_key]) # child output = {out_key: item_data}; unwrap to the element of type T

            return {"collection": {"items": items}} # the map node's own output slot

        task = asyncio.create_task(gather_and_recompose())
        self._child_tasks.add(task) # even if its a ndoe the map node gets added to child task because tis processes are force stopped either way
        self._pending[task] = node_def
        return task
    
    async def _start_ready_nodes(self, inputs:dict, ready:list[NodeDef]):
        for node_def in ready:
            if self.is_subgraph_node(node_def.id):
                task = await self._start_subgraph(inputs, node_def)
            elif self.is_input_node(node_def.id):
                task = await self._start_input_node(inputs, node_def)
            elif self.is_map_node(node_def.id):
                task = await self._start_map_node(inputs, node_def)
            else:
                node_spec, contract_slice, schema_slice = self._node_slice(node_def)
                payload = RunnerInput(
                    node_def=node_def,
                    input = inputs[node_def.id],
                    node=node_spec,
                    contract=contract_slice,
                    schemas=schema_slice,
                    extra_bindings = self._graph_global_resources,
                    run_id=self._run_id,
                    loop_count = self._loop_run_count.get(node_def.id, None),
                    user_id=self._user_id,
                )

                task = asyncio.create_task(
                    workflow.execute_activity(
                        node_runner,
                        arg=payload,
                        start_to_close_timeout=self.ACTIVITY_TIMEOUT,
                        heartbeat_timeout=self.ACTIVITY_HEARTBEAT_TIMEOUT,
                        retry_policy=RetryPolicy(maximum_attempts=self.MAX_ATTEMPTS),
                    )
                )
            self._pending[task] = node_def # all started tasks are saved in pending
        ready.clear() # clear the caller's list in place (rebinding `ready = []` would leave it untouched → nodes re-run every iteration)

    async def _force_pause_handling(self, pause_task: asyncio.Future[None], done: set[asyncio.Task], ready: list[NodeDef]):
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

    def _handle_loop_output(self, output: tuple[int, dict], node_def: NodeDef, inputs: dict) -> dict[str, dict]:
        run_count, output_ = output                      # unpack tuple
        self._loop_run_count[node_def.id] = run_count
        inputs[node_def.id].pop('loop', None) # every time the loop node is clalled its loop condition gets 
        return output_
        # deleted and only the "start" slot remains filled
        # this allows loop to hot restart from the beginning of the loop

    def _handle_subgraph_output(self, output: dict[str, dict], node_id:str, task) -> dict[str, dict]:
        # Surface the child's sink outputs, prefixed by this subgraph
        # node id so internal sinks still show (and stay distinct)
        # rather than nesting the child's whole message dict.
        for inner_id, fields in output["message"].items():
            self._final_msg_to_user[f"{node_id}.{inner_id}"] = fields
        output_ = output["output"]
        self._child_handles.pop(node_id, None)
        self._child_tasks.discard(task) 
        return output_

    def _set_subgraph_output(self, output, node_def, _def):
        if self.IS_SUBGRAPH:
            for slot in output:
                slot_name = f"{node_def.id}.{slot}"
                if slot_name in _def.mapping.internal_output_mapping:
                    self._workflow_output[slot_name] = output[slot]
        
    def _output_routing(self, to_node_id:str, inputs:dict, next_node_def:NodeDef, ready:list[NodeDef]):
        if self.is_loop_node(to_node_id):
            if "loop" not in inputs[to_node_id]: # with succrent set up no need to check for "start" in inputs[to_node_id], as it always is
                self._loop_run_count[to_node_id] = 0
                
            ready.append(next_node_def)
            self._completed_node_ids.discard(next_node_def.id)
        else:
            if self._required_ports[to_node_id].issubset(inputs[to_node_id]): 
                ready.append(next_node_def)
                self._completed_node_ids.discard(next_node_def.id)

    @abstractmethod
    def _set_workflow_output(self):
        ...

    # Shared scheduling loop. NOT decorated with @workflow.run — Temporal requires
    # each concrete workflow class to declare its own @workflow.run, so the
    # subclasses each expose a thin run() that delegates here.
    async def _run_impl(
                self,
                workflow_input: BaseExecutorInput
            ) -> dict:
        ready: list[NodeDef] = []
        inputs: dict[str, dict] = {}
        
        _def =  workflow_input.graph_def

        self._subgraphs_dict = workflow_input.subgraph_dict
        self.nodes = workflow_input.nodes_dict
        self.contracts = workflow_input.contracts_dict
        self.schemas = workflow_input.schemas_dict

        self._initialize_fields(workflow_input)
        await self._initialize_inputs(
            inputs=inputs,
            graph_def=_def
        )
        self._populate_triggers(
            ready=ready,
            inputs=inputs,
            graph_def=_def
        )

        slot_port_mapping = _def.next_node_ids() # slot name is first key of output, then get to_port,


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
                    await self._start_ready_nodes(inputs, ready)

                # wait until either a task finishes or until force puase is triggered
                pause_task = asyncio.ensure_future(workflow.wait_condition(lambda: self._force_paused))
                done, _ = await workflow.wait(
                    [*self._pending.keys(), pause_task],
                    return_when=asyncio.FIRST_COMPLETED,
                )

                await self._force_pause_handling(pause_task, done, ready)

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
                       output = self._handle_loop_output(output, node_def, inputs)
                    elif self.is_sink_node(node_def.id):
                        self._final_msg_to_user[node_def.id] = output # sink returns its named-field output dict
                    elif self.is_subgraph_node(node_def.id):
                        output = self._handle_subgraph_output(output, node_def.id, task)

                    self._completed_tasks += 1
                    self._completed_node_ids.add(node_def.id)

                    
                    # current node defintion: node_def
                    # loop through the slots of subgraph_def
                    # use subgraph_def.mapping[f"node_id.slot"] to find the Output key
                    # double check that node_id = outpu_key.node_di, same with slot
                    # add wrkflow_output[f"node_id.slot"] = 
                    self._set_subgraph_output(output, node_def, _def)
                    for to_node_id, key_map in slot_port_mapping.get(node_def.id, {}).items(): # list of nodes that use output from the current node, need to map output

                        input_ = {to_port: output[from_slot] for from_slot, to_port in key_map if from_slot in output} # this utmatically filter for only the output that is input od the to_node
                        
                        if not input_: # prevents concurrent loops
                            continue
                        
                        # merges new partial input with some input partially filled out previously   
                        next_node_def = _def.nodes[to_node_id] 

                        # checks that input dictionary contains all the necessary keys
                        # each key is a port, and each port has an input schema
                        # input schema is not checked, but if it is incomplete will throw a ValidationError in node_runner
                        inputs[to_node_id] = inputs.get(to_node_id, {}) | input_ # still still needed for both when loop gets called yby previous loop node
                        
                        self._output_routing(to_node_id, inputs, next_node_def, ready)
        except asyncio.CancelledError:
            await asyncio.shield(self._cleanup_files())   # shielded: survives the pending cancel
            raise
        except ApplicationError:
            await self._cleanup_files()                   # failed: clean then propagate (stays FAILED)
            raise
        
        await self._cleanup_files()   # completed: clean before returning

        return self._set_workflow_output()