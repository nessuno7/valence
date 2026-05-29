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

    def find_trigger(self) -> NodeDef: # for now only testing linear graphs, so only one trigger
        nodes_with_incoming_edges = {edge.to_node_id for edge in self.edges} # returns a list of node_id that at least 1 edge points to
        trigger = [
            node_def for node_id, node_def in self.nodes
            if node_id not in nodes_with_incoming_edges 
        ]

        return trigger[0] # change later as now it is being tested when it only contains one trigger

    def next_edge(self, node_id:str, slot_name:str) -> EdgeDef:
        for edge_def in self.edges:
            if edge_def.from_node_id == node_id and edge_def.from_slot == slot_name:
                return edge_def
        
        return None
    




