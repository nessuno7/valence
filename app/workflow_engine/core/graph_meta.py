import networkx as nx
from .graph_def import GraphDef
from ..nodes.loop import BaseLoopNode
from ..nodes.registry import resolve
"""
wrapper for GraphDef to NetwrokX for topological analysis of graph and loops
"""

class GraphMeta:

    def __init__(self, graph_def: GraphDef):
        self.graph_def = graph_def
        self.G = self.build()
        self.triggers: list[str] = [n for n, d in self.G.in_degree() if d == 0]

    def build(self) -> nx.DiGraph:
        G = nx.DiGraph()
        for node_id in self.graph_def.nodes.keys():
            G.add_node(node_id) # type=node_def.type, config = node_def.config not needed, as types are not checked
        for edge in self.graph_def.edges:
            G.add_edge(edge.from_node_id, edge.to_node_id, from_slot=edge.from_slot, to_port=edge.to_port)
        return G
    
    def find_cycles(self) -> list[list[str]]: # used to check for cycles
        return [list(c) for c in nx.simple_cycles(self.G)]
    
    def is_acyclic(self) -> bool: # used for runner
        return nx.is_directed_acyclic_graph(self.G)

    def descendants(self, node: str) -> set[str]: # useful for later nested loops
        return set(nx.descendants(self.G, node))

    def topological_layers(self) -> list[list[str]]:
        return [list(layer) for layer in nx.topological_generations(self.G)]
    
    def find_invalid_cycles(self) -> list[list[str]]:
        # checks for edges in the graph:
        # if there is no edge that connect the continue output slot of the loop condition node type
        # with a node in the loop then the cycle is not valid
        
        invalid_cycles: list[list[str]] = []

        for cycle in self.find_cycles():
            cycle_set = set(cycle)
            for nodeid in cycle_set:
                input_in_loop = False
                output_in_loop = False
                input_out_loop = True
                output_out_loop = True
                
                # these varbel are not checked because it is up to the user's common sense 
                # bad_continue_outside = False # the continue port of the loop node is also outside the loop
                # bad_break_inside = False # the break port of the loop node is inside the loop
                # bad_loop_from_outside = False # loop slot is connected to a node not in the cycle
                # bad_start_from_in = False # start slot is connected to a node inside the loop
                
                if issubclass(resolve(self.graph_def.nodes[nodeid].type), BaseLoopNode): # if node is a Loop, chec that there is an edge in the cycle that is connected to 
                    if not output_in_loop or output_out_loop:
                        for _, s, data in self.G.out_edges(nodeid, data=True):
                            if data["from_slot"] == "continue":
                                if s in cycle_set:
                                    output_in_loop=True
                            elif data["from_slot"] == "break":
                                if s in cycle_set: # this only check if it is attached wrong (does not check whether it is attached at all due to subgraph edgecase)
                                    output_out_loop=False
                    if not input_in_loop or input_out_loop:
                        for p, _, data in self.G.in_edges(nodeid, data=True):
                            if data["to_port"] == "loop":
                                if p in cycle_set:
                                    input_in_loop=True
                            elif data["to_port"] == "start":
                                if p in cycle_set: # this only check if it is attached wrong (does not check whether it is attached at all due to subgraph edgecase)
                                    input_out_loop=False

                    if input_in_loop and output_in_loop and input_out_loop and output_out_loop:
                        break
            if not input_in_loop or not output_in_loop or not input_out_loop or not output_out_loop:
                invalid_cycles.append(cycle)

        return invalid_cycles
            





        