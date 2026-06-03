'''
Main workflow 
'''

from temporalio import workflow
from datetime import timedelta
import asyncio

with workflow.unsafe.imports_passed_through():
    from ..core.graph import GraphDef
    from ..core.node import NodeDef
    from ..activities.builtin import node_runner
    from ..nodes.registry import resolve

@workflow.defn
class GrapExecutor:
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
            
            for node_def in ready:
                task = asyncio.create_task(
                    workflow.execute_activity(
                        node_runner,
                        args=[node_def, inputs[node_def.id]],
                        start_to_close_timeout=timedelta(seconds=30),
                    )
                )
                pending[task] = node_def # all started tasks are saved in pending
                # TODO
                # consider deleting the input after node is executed, its output will be saved to DB
                # this is needed for UI

            ready = [] # all ready tasks have been started, so ready is now empty
            done, _ = await asyncio.wait(pending.keys(), timeout=None, return_when=asyncio.FIRST_COMPLETED) # from docs list of tasks, timeout, return condition

            for task in done:
                node_def = pending.pop(task) # 
                output = task.result()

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
        
        # TODO
        # might need final output                
        return {}
                 




