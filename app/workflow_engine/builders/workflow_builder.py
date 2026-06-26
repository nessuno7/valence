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

from ..core.graph_def import GraphDef
from ..core.node import NodeDef
from ..core.edge import EdgeDef
from ..nodes.registry import resolve
from pydantic import BaseModel
from ..nodes.subgraph import BaseSubgraphNode
from .subgraph_builder import SubgraphBuilder, OkSubgraph
from functools import partial
from ..core.subgraph_def import SubgraphDef, SubgraphNotFoundError, SubgraphMappingNotSavedError, SubgraphCycleError
from .base_builder import Ok, Err, BaseBuilder
from dataclasses import dataclass

@dataclass
class OkGraph(Ok):
    value:str = ""


class GraphBuilder(BaseBuilder):
    def __init__(self, func):
        super().__init__("Graph")
        self._get_subgraph_def: partial[SubgraphDef] = func

    def define_internal_mapping(self, _seen: tuple[str, ...]) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        for node_id, node_def in self._nodes.items():
            node_type = resolve(node_def.type)
            if issubclass(node_type, BaseSubgraphNode):
                match self.build_subgraph(node_def, _seen).validate_with_errors(_seen + (node_def.config["subgraph_id"],)):
                    case OkSubgraph(schema, _):
                        self._all_input_schemas[node_id] = schema.external_input_ports # node_id.port is the name of the port
                        self._all_output_schemas[node_id] = schema.external_output_slots
                    case Err(err):
                        return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err])                
            else:
                self._all_input_schemas[node_id] = node_type.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_type.contract.output_slots
        return None
    
    def _recursive_schema_population(self, _seen: tuple[str, ...])-> Err | None:
        try:
            match self.define_internal_mapping(_seen):
                case Err(err):
                    return Err(err)
                case None:
                    return None
        except SubgraphCycleError as e:
            return Err([f"Subgraph cycle: {' -> '.join(e.cycle)}"])
        except SubgraphNotFoundError as e:
            return Err([f"Subgraph '{e.subgraph_id}' is missing — it may have been deleted"])

    def _input_satisfied(self, node_id:str, node_def:NodeDef, input_satisfied: dict[str, bool], output_satisfied: dict[str, bool], errors: list[str]):
        unconnected_in  = [p for p, ok in input_satisfied.items()  if not ok]
        unconnected_out = [p for p, ok in output_satisfied.items() if not ok]
        if unconnected_in:
            msg = f"Node '{node_id}' ({node_def.type}): unconnected input ports {unconnected_in}"
            print(f"{self._type_name} Error {msg}")
            errors.append(msg)
        # Sinks declare no output slots (their terminal payload travels out-of-band),
        # so output_satisfied is empty for them and this never fires.
        if unconnected_out:
            msg = f"Node '{node_id}' ({node_def.type}): unconnected output slots {unconnected_out}"
            print(f"{self._type_name} Error {msg}")
            errors.append(msg)

    def endpoint_check(self, t: bool, s: bool, errors:list[str]):
        if not t:
            msg = "No trigger node found in graph"
            print(f"{self._type_name} Error {msg}")
            errors.append(msg)
        if not s:
            msg = "No sink node found in graph"
            print(f"{self._type_name} Error {msg}")
            errors.append(msg)

    def return_error(self, errors) -> Err | Ok:
        if errors:
            return Err(errors)
        else:
            return OkGraph()
    
    def validate(self) -> bool:
        match self.validate_with_errors():
            case Err(errors):
                return False
            case OkGraph():
                return True