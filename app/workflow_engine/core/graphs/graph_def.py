from pydantic import BaseModel
from ..node import NodeDef
from..edge import EdgeDef
from ..binding import ResourceRef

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
    resources: dict[str, ResourceRef] # alias -> ResourceRef. REQUIRED (no default): every caller passes it explicitly (row.resources / body.resources / {}) so a forgotten resources fails loudly. NOT None — the executor dict-unions it (resources | ...)

    def find_triggers(self) -> list[NodeDef]:
        nodes_with_incoming_edges = {edge.to_node_id for edge in self.edges} # returns a list of node_id that at least 1 edge points to
        triggers = [
            node_def for node_id, node_def in self.nodes.items()
            if node_id not in nodes_with_incoming_edges
        ]
        return triggers

    # unique list that returns all the nodes that exit the current node (with id==node_id)
    def next_node_ids(self) -> dict[str, dict[str, list[tuple[str, str]]]]: # {from_node_id: {to_node_id: [(from_slot, to_port)]}}
        nni_dict = {}
        for edge_def in self.edges:
            nni_dict.setdefault(edge_def.from_node_id, {}).setdefault(edge_def.to_node_id, []).append(
                (edge_def.from_slot, edge_def.to_port)
            )
        return nni_dict










