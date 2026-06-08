'''
Main workflow 
'''

from temporalio import workflow
from datetime import timedelta
import asyncio

from temporalio.exceptions import ActivityError, CancelledError
from temporalio.common import RetryPolicy

with workflow.unsafe.imports_passed_through():
    from ..core.graph import GraphDef
    from ..core.node import NodeDef
    from ..activities.node_runner import node_runner
    from ..nodes.registry import resolve

@workflow.defn
class GrapExecutor:

    def __init__(self):
        self._soft_paused = False
        self._force_paused = False
        self._finished = False
        self._completed_tasks = 0
        self._number_pending = 0
        self._pending_node_ids: set[str] = set() # list of pending node ids 
        self._completed_node_ids: set[str] = set() # list of completed node ids 
    

    @workflow.query
    def completed_tasks(self):
        return self._completed_tasks
    
    @workflow.signal
    async def resume(self):
        self._soft_paused= False
        self._force_paused = False

    @workflow.signal
    async def pause(self):
        self._soft_paused= True

    @workflow.signal
    async def force_pause(self):
        self._force_paused = True
    
    @workflow.query
    def status(self):
        # Structured response: `phase` is the machine-readable state (consumed
        # by the API/frontend state machine), `message` is the human string
        # (shown in the UI). `pending`/`completed` are exposed directly so
        # callers don't have to parse them out of the message.
        if self._finished:
            phase, message = "completed", "COMPLETED"
        elif self._force_paused:
            phase = "force_paused"
            message = f"FORCE PAUSED — {self._completed_tasks} tasks completed, {self._number_pending} cancelled"
        elif self._soft_paused and self._number_pending > 0:
            phase = "soft_pausing"
            message = f"SOFT PAUSING — waiting for {self._number_pending} in-flight task(s) to finish"
        elif self._soft_paused:
            phase = "soft_paused"
            message = f"SOFT PAUSED — {self._completed_tasks} tasks completed"
        else:
            phase = "running"
            message = f"RUNNING — {self._number_pending} in flight, {self._completed_tasks} completed"
        return {
            "phase": phase,
            "pending": self._number_pending,
            "completed": self._completed_tasks,
            # Per-node id lists for the canvas tinting (sorted so JSON output
            # is deterministic; sets aren't JSON-serializable directly).
            "pending_nodes": sorted(self._pending_node_ids),
            "completed_nodes": sorted(self._completed_node_ids),
            "message": message,
        }

    @workflow.run
    async def run(self, graph_def: GraphDef) -> dict:
        ready: list[NodeDef] = graph_def.find_triggers()
        inputs: dict[str, dict] = {}
        for trigger in ready:
            inputs[trigger.id] = {} # initially set as {} as triggers needs no input
        pending: dict[asyncio.Task, NodeDef] = {}  # running tasks → their node

        '''
        {
            "id_1": { #this will follow the input schema for node with id="id_1"

            },
            ""id_2:{
            }
        }
        '''

        # async task execution (no need for topological search of DAG):
        # 1- each node_runner wrapped in asyncio task
        # all tasks that can run are wrapped singulalry in asyncio tasks
        # 2- they get trasnferred to pedning dict
        # 3- wait until one task finishes (async.wait)
        # 4- process the output, and see which otehr tasks can be run, append them to ready
        # 5- loop as long as there are ready or pending tasks

        while ready or pending: # check that there ar some tasks running or waiting to run
            # Keep _number_pending update before any await so status queries correct number
            self._number_pending = len(pending)

            # soft pause: wait for all in-flight tasks to finish before holding
            if self._soft_paused and not pending:
                await workflow.wait_condition(lambda: not self._soft_paused)

            if not self._soft_paused:
                for node_def in ready:
                    task = asyncio.create_task(
                        workflow.execute_activity(
                            node_runner,
                            args=[node_def, inputs[node_def.id]],
                            start_to_close_timeout=timedelta(seconds=30),
                            retry_policy=RetryPolicy(maximum_attempts=3),
                        )
                    )
                    pending[task] = node_def # all started tasks are saved in pending
                    self._pending_node_ids.add(node_def.id)
                    # TODO
                    # consider deleting the input after node is executed, its output will be saved to DB
                    # this is needed for UI
                ready = []

            self._number_pending = len(pending)

            # wait until either a task finishes or force puased is triggered
            pause_task = asyncio.ensure_future(workflow.wait_condition(lambda: self._force_paused))
            done, _ = await workflow.wait(
                [*pending.keys(), pause_task],
                return_when=asyncio.FIRST_COMPLETED,
            )

            if pause_task in done:
                tasks_to_cancel = [t for t in pending if t not in done]
                for task in tasks_to_cancel:
                    task.cancel()
                for task in tasks_to_cancel:
                    try:
                        await task
                    except ActivityError as e:
                        if not isinstance(e.__cause__, CancelledError):
                            raise
                    cancelled_node = pending[task]
                    ready.append(cancelled_node)
                    # Cancelled-during-force-pause: remove from pending as they are non running anymore, add to ready so tha they run next batch
                    self._pending_node_ids.discard(cancelled_node.id)
                pending.clear()
                await workflow.wait_condition(lambda: not self._force_paused)
            else:
                pause_task.cancel()
                try:
                    await pause_task
                except (asyncio.CancelledError, Exception):
                    pass

            await workflow.sleep(timedelta(seconds=2))

            for task in done:
                try:
                    node_def = pending.pop(task) # in case node has already been popped from pending
                except KeyError:
                    continue
                try:
                    output = task.result()
                except ActivityError as e:
                    workflow.logger.error(f"node {node_def.id} failed after retries: {e}")
                    self._finished = True
                    # Activity has failed: TODO stronger error porpagation to frontend to implement 
                    self._pending_node_ids.discard(node_def.id)
                    return {"error": str(e), "failed_node": node_def.id}
                self._completed_tasks += 1
                self._pending_node_ids.discard(node_def.id)
                self._completed_node_ids.add(node_def.id)

                next_node_ids = graph_def.next_node_ids(node_id=node_def.id) # slot name is first key of output, then get to_port,
                for to_node_id in next_node_ids: # list of nodes that use output from the current node, need to map output
                    key_map = graph_def.slot_port_map(from_node_id=node_def.id, to_node_id=to_node_id)
                    input_ = {key_map.get(k, k): v for k, v in output.items() if k in key_map} # this utmatically filter for only the output that is input od the to_node
                    
                    # merges new partial input with some input partially filled out previously   
                    inputs[to_node_id] = input_ | inputs.get(to_node_id, {})

                    next_node_def = graph_def.nodes[to_node_id] 
                    required_ports = set(resolve(next_node_def.type).contract.input_ports.keys())

                    # checks that input dictionary contains all the necessary keys
                    # each key is a port, and each port has an input schema
                    # input schema is not checked, but if it is incomplete will throw a ValidationError in node_runner
                    if required_ports.issubset(inputs[to_node_id]): 
                        ready.append(next_node_def)
        
        self._finished = True
        # TODO
        # might need final output                
        return {}
                 




