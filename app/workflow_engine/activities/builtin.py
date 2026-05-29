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

'''


with workflow.unsafe.imports_passed_through():
    from ..core.node import NodeDef
    from ..nodes.registry import resolve


@activity.defn
async def node_runner(node_def: NodeDef, input: dict): #input dict should have alòready been normalized, it will also be checked in runner
    #node_def = NodeDef.model_validate(node_def) # makes sure node_def is correct in case you pass in dict insetad of NodeDef obejct

    node_class = resolve(node_def.type) # finds the node class that was saved in the registry by calling @register_node()
    node = node_class() # instantiating a new object of the node class 

    return await node.execute(input=input)