from pydantic import BaseModel
from .node import NodeDef
from.edge import EdgeDef


'''
Wrapper to define a graph

class GraphDef:
    nodes: dict[str, NodeDef] -> maps NodeDef to their key
    edges: list[EdgeDef] -> edges cannot be map as they must be keyed by many parameters
    
'''
# BaseModel is immutable by default

class GraphDef(BaseModel):
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]

    def find_triggers(self) -> list[NodeDef]: # for now only testing linear graphs, so only one trigger (however already implemented for multiple triggers)
        nodes_with_incoming_edges = {edge.to_node_id for edge in self.edges} # returns a list of node_id that at least 1 edge points to
        triggers = [
            node_def for node_id, node_def in self.nodes.items()
            if node_id not in nodes_with_incoming_edges
        ]
        return triggers 

    '''
    can access directly, no need for function
    def fetch_node(self, node_id: str)-> NodeDef:
        return self.nodes[node_id] 
    '''
    def next_edge(self, node_id:str, slot_name:str) -> EdgeDef:
        for edge_def in self.edges:
            if edge_def.from_node_id == node_id and edge_def.from_slot == slot_name:
                return edge_def        
        return None

    # unique list that returns all the nodes that exit the current node (with id==node_id)
    def next_node_ids(self, node_id: str) -> list[str]:
        return list(set(edge_def.to_node_id for edge_def in self.edges
                if edge_def.from_node_id == node_id))


    # return list of all outgoing edges from node with id==from_node_id (used to map output to inputs of next node)
    # and to node with id== to_node_id
    # used to map output to inputs of node pairs, even if a node has multiple output nodes
    def slot_port_map(self, from_node_id:str, to_node_id: str) -> dict:
        r_ = {} # setting up the key map
        for edge_def in self.edges:
            if edge_def.from_node_id == from_node_id and edge_def.to_node_id == to_node_id:
                r_[edge_def.from_slot] = edge_def.to_port 
        return r_ 









