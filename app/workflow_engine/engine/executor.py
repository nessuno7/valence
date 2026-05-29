'''
Main workflow 
'''

from temporalio import workflow
from datetime import timedelta

with workflow.unsafe.imports_passed_through():
    from ..core.graph import GraphDef
    from ..activities.builtin import node_runner

@workflow.defm
class GrapExecutor:
    @workflow.run
    async def run(self, graph_def: GraphDef) -> dict:
        node_def = graph_def.find_trigger()
        input = {} # initially set as {} as trigger needs no input

        while node_def is not None:
            output = await workflow.execute_activity(
                node_runner,
                input=[node_def, {}],
                start_to_close_timeout=timedelta(seconds=30),
            )

            edge = graph_def.next_edge() # slot name is first key of output, then get to_port,
            # and replace in the output dict slot name with to_port, that will be the input for the next node  
            # finish function next time