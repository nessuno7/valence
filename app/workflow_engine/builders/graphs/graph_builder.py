from ...core.node import NodeDef
from ...dev.nodes.special.subgraph import BaseSubgraphNode
from .subgraph_builder import OkSubgraph
from functools import partial
from ...core.graphs.subgraph_def import SubgraphDef, SubgraphNotFoundError, SubgraphCycleError
from .base_builder import Ok, Err, BaseBuilder
from dataclasses import dataclass
from ...dev.nodes.map.reference import SubgraphReferenceNode
from app.workflow_engine.dev.nodes.base import BaseNode

@dataclass
class OkGraph(Ok):
    subgraphs: dict[str, SubgraphDef]
    all_nodes: dict[str, type[BaseNode]]
    # contracts_def: dict[str, dict[str, ]] # dict[name, {"input_ports": dict[port, schema], "output_slots": dict[slot,schema], "config_schema": schema}]
    # schema_def: dict[str, dict] 

class GraphBuilder(BaseBuilder):
    def __init__(self, func, ref_check_func, user_nodes_dict):
        super().__init__("Graph", ref_check_func=ref_check_func, user_nodes_dict=user_nodes_dict)
        self._get_subgraph_def: partial[SubgraphDef] = func

    def define_internal_mapping(self, _seen: tuple[str, ...]) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        for node_id, node_def in self._nodes.items():
            node_type = self.resolve_node(node_def.type)
            if issubclass(node_type, BaseSubgraphNode):
                sub_builder = self.build_subgraph(node_def, self._all_subgraph_defs,_seen)
                result = sub_builder.validate_with_errors(_seen + (node_def.config["subgraph_id"],))
                self._warnings.extend(sub_builder._warnings)
                match result:
                    case OkSubgraph(schema, mapping):
                        self._all_input_schemas[node_id] = schema.external_input_ports # node_id.port is the name of the port
                        self._all_output_schemas[node_id] = schema.external_output_slots

                        subgraph_def = SubgraphDef(nodes=sub_builder._nodes, edges=sub_builder._edges, resources=sub_builder._bindings, mapping=mapping)
                        self._all_subgraph_defs[node_def.config["subgraph_id"]] = subgraph_def

                    case Err(err):
                        return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err])    
            elif issubclass(node_type, SubgraphReferenceNode):
                # the ref node has its own (static) contract — register its ports so the
                # shared validate loop can check the edge into the map's "subgraph" port
                self._all_input_schemas[node_id] = node_type.contract.input_ports
                self._all_output_schemas[node_id] = node_type.contract.output_slots
                sub_builder = self.build_subgraph(node_def, self._all_subgraph_defs,_seen)
                result = sub_builder.validate_with_errors(_seen + (node_def.config["subgraph_id"],))
                self._warnings.extend(sub_builder._warnings)
                match result:
                    case OkSubgraph(schema, mapping):
                        subgraph_def = SubgraphDef(nodes=sub_builder._nodes, edges=sub_builder._edges, resources=sub_builder._bindings, mapping=mapping)
                        self._all_subgraph_defs[node_def.config["subgraph_id"]] = subgraph_def
                        if len(schema.external_output_slots) != 1:
                            return Err([f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                                        f"a map processor must expose exactly one output slot, found {len(schema.external_output_slots)}"])
                        if len(schema.external_input_ports) != 1:
                            return Err([f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                                        f"a map processor must expose exactly one input port, found {len(schema.external_input_ports)}"])

                        output_schema = next(iter(schema.external_output_slots.values()))
                        input_schema = next(iter(schema.external_input_ports.values()))
                        path: list[str] = []
                        if not self._types_match(output_schema, input_schema, path):
                            trace = " → ".join(reversed(path))
                            detail = f" (at {trace})" if trace else ""
                            return Err([f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                                        f"a map processor must map a type to itself, but input is {input_schema.__name__} "
                                        f"and output is {output_schema.__name__}{detail}"])

                        self._map_type_dict[node_def.id] = output_schema # the single (and only) external boundary type, A in Collection[A]
                    case Err(err):
                        return Err([f"Subgraph refernce node '{node_id}', poitning to subgraph '{node_def.config['subgraph_id']}': {m}" for m in err])            
            else:
                self._all_input_schemas[node_id] = node_type.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_type.contract.output_slots
        return self._handle_map_schema()
    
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
            return OkGraph(self._all_subgraph_defs, self._used_nodes())
    
    def validate(self) -> bool:
        match self.validate_with_errors():
            case Err(errors):
                return False
            case OkGraph():
                return True