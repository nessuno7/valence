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


'''
This is the @acitvity.defn function that walks through all nodes of the graph:
in v1 only linear graphs are used (no branches)
1- find trigger
2- excute trigger and call to next node
3- loop until reach a sink

(int the end v1 already implemented gates and mergers)
'''


with workflow.unsafe.imports_passed_through():
    from ..core.node import NodeDef
    from ..nodes.registry import resolve
    from .. import nodes  # triggers all @register_node decorators


@activity.defn
async def node_runner(node_def: NodeDef, input: dict): #input dict should have already been normalized, it will also be checked in runner
    # Temporal serializes arguments to JSON between the workflow and the activity
    # makes sure node_def is correct in case you pass in dict insetad of NodeDef obejct
    if isinstance(node_def, dict):
        node_def = NodeDef.model_validate(node_def)

    node_class = resolve(node_def.type) # finds the node class that was saved in the registry by calling @register_node()
    node = node_class() # instantiating a new object of the node class 
    
    # TODO
    # after v1, we will implement user input, and we will have to
    # merge node_def.config with input
    return await node.execute(inputs=input)