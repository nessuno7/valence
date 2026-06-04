'''
class Graphbuilder:
    name: str
    id: str
    _nodes: dict[str, NodeDef] = {}
    _edges: list[EdgeDef] = []

    add_node():

    add_edge():

    build()-> GraphDef:

    check_compatibily()-> bool: (could also raise an error)

'''

from ..core.graph import GraphDef
from ..core.node import NodeDef
from ..core.edge import EdgeDef
from ..nodes.trigger import BaseTriggerNode
from ..nodes.sink import BaseSinkNode
from ..nodes.registry import resolve

class GraphBuilder:
    def __init__(self, name: str):
        self.name = name
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []

    def add_node(self, id: str, type: str, config: dict = {}) -> "GraphBuilder":
        self._nodes[id] = NodeDef(id=id, type=type, config=config)
        return self

    def add_edge(self, from_node: str, from_slot: str, to_node: str, to_port: str) -> "GraphBuilder":
        self._edges.append(EdgeDef(
            from_node_id=from_node,
            from_slot=from_slot,
            to_node_id=to_node,
            to_port=to_port,
        ))
        return self

    def build(self) -> GraphDef:
        return GraphDef(
            name=self.name,
            nodes=self._nodes,
            edges=self._edges,
        )
    
    def validate(self)-> bool:
        # check there are no disconnected edge, also checks that there is at least 1 trigger and 1 sink
        t = False
        s = False

        for node_id, node_def in self._nodes.items():
            # in_ = False don't need these anymore, checking all input ports and output slots are occupied does include that 
            # out_ = False
            
            input_port_contracts = resolve(node_def.type).contract.input_ports # all ports must have an input
            output_slots = resolve(node_def.type).contract.output_slots
            output_schema = resolve(node_def.type).contract.output_schema

            input_satisfied: dict[str, bool] = {
                port: False for port in input_port_contracts.keys()
            }
            output_satisfied: dict[str, bool] = {
                slot: False for slot in output_slots
            }
            
            if issubclass(resolve(node_def.type), BaseTriggerNode):
                t = True
            elif issubclass(resolve(node_def.type), BaseSinkNode):
                s = True 

            # find all inbound edges and try create the input map from the output of the previous nodes
            # 1- get the output shema of all the from nodes, create the input dict, check that with the input shcema of the to_node
            # if throws ValidationError then issue is present

            for edge_def in self._edges:
                if edge_def.to_node_id == node_id: # node_def is the input, cannot be a sink
                    edge_input_port = edge_def.to_port
                    if edge_input_port not in input_port_contracts:
                        print(f"GraphBuilder Error node id {node_id}: input port {edge_input_port} not in node type {node_def.type}")
                        print(f"Valid input ports are: {input_port_contracts.keys()}")
                        return False
                    
                    from_node = self._nodes[edge_def.from_node_id]
                    # output_slot = edge_def.from_slot  not needed as all output slots have the same output schema

                    output_contract = resolve(from_node.type).contract.output_schema # output schema is only one
                    if output_contract is not input_port_contracts[edge_input_port]:
                        print(f"GraphBuilder Error node id {node_id}:")
                        print(f"output contract at output slot {edge_def.from_slot} from node of type {from_node.type} does not match input contract at port {edge_input_port} to node type {node_def.type}")
                        return False
                    else:
                        # update list that checks that all input ports are connected 
                        input_satisfied[edge_input_port] = True 
                        
                elif edge_def.from_node_id == node_id: #  node_def is the output, cannt be a trigger
                    edge_output_slot = edge_def.from_slot
                    if edge_output_slot not in output_slots:
                        print(f"GraphBuilder Error node id {node_id}: output slot {edge_output_slot} not in node type {node_def.type}")
                        print(f"Valid output slots are: {output_slots}")
                        return False
                    
                    to_node =  self._nodes[edge_def.to_node_id]
                    if edge_def.to_port not in resolve(to_node.type).contract.input_ports:
                        continue  # invalid port will be caught later, continu skips curretn interation

                    input_contract = resolve(to_node.type).contract.input_ports[edge_def.to_port]
                    if output_schema is not input_contract:
                        print(f"GraphBuilder Error node id {node_id}:")
                        print(f"input contract at input port {edge_def.to_port} to node of type {to_node.type} does not match output contract at slot {edge_output_slot} to node type {node_def.type}")
                        return False
                    else:
                        # update list that checks that all output slots are connected 
                        output_satisfied[edge_output_slot] = True

            if not all(input_satisfied.values()):
                print(f"GraphBuilder Error node id {node_id}: too few inputs for node type {node_def.type}")
                print(f"Empty input ports:  {[port for port in input_satisfied if not input_satisfied[port]]}")
                return False

            if not all(output_satisfied.values()):
                print(f"GraphBuilder Error node id {node_id}: too few outputs for node type {node_def.type}")
                print(f"Empty output slots:  {[port for port in output_satisfied if not output_satisfied[port]]}")
                return False
        
        if not t:
            print("GraphBuilder Error: no trigger node found")
            return False
        if not s:
            print("GraphBuilder Error: no sink node found")
            return False
        return True