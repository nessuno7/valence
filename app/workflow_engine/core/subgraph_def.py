from pydantic import BaseModel, ConfigDict
from .node import NodeDef
from.edge import EdgeDef
from dataclasses import dataclass, field


class SubgraphNotFoundError(Exception):
    """A node references a subgraph id that does not exist."""
    def __init__(self, subgraph_id: str):
        self.subgraph_id = subgraph_id
        super().__init__(f"subgraph '{subgraph_id}' not found")


class SubgraphMappingNotSavedError(Exception):
    """A nested subgraph exists but has no saved internal mapping (it was saved invalid)."""

class SubgraphCycleError(Exception):
    """A subgraph transitively contains itself. `cycle` is the ordered loop of subgraph ids."""
    def __init__(self, cycle: list[str]):
        self.cycle = cycle
        super().__init__("subgraph cycle: " + " -> ".join(cycle))
    
'''
Wrapper to define a graph

class GraphDef:
    nodes: dict[str, NodeDef] -> maps NodeDef to their key
    edges: list[EdgeDef] -> edges cannot be map as they must be keyed by many parameters
    
'''
# BaseModel is immutable by default

class InputKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    node_id: str
    port: str

class OutputKey(BaseModel):
    model_config = ConfigDict(frozen=True)
    node_id: str
    slot: str

@dataclass
class SubgraphSchema:
    external_input_ports: dict[str, type[BaseModel]] = field(default_factory=dict) # {f"node_id.port" : input_schema}
    external_output_slots: dict[str, type[BaseModel]] = field(default_factory=dict) # {f"node_id.slot" : output_schema}

class InternalMapping(BaseModel): # this will be saved to db
    internal_input_mapping: dict[str, InputKey] = {} # {f"node_id.port" : InputKey}
    internal_output_mapping: dict[str, OutputKey] = {} # {f"node_id.slot" : OutputKey}
    terminal_outputs: set[str] = set() # set(sink id), node must be a sink
    # terminal_output_slots does not have to e connected, it gets outputted straight to frontend terminal

class SubgraphDef(BaseModel):
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]
    schema: SubgraphSchema | None = None # TODO: might break logci with None default, refator later to sub_schema
    mapping: InternalMapping | None = None # none by deafult, saved to db
    
    def find_triggers(self) -> list[NodeDef]: # for now only testing linear graphs, so only one trigger (however already implemented for multiple triggers)
        nodes_with_incoming_edges = {edge.to_node_id for edge in self.edges} # returns a list of node_id that at least 1 edge points to
        triggers = [
            node_def for node_id, node_def in self.nodes.items()
            if node_id not in nodes_with_incoming_edges
        ]
        return triggers 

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
    

