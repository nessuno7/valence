from ...core.node import NodeDef
from ...dev.nodes.special.subgraph import BaseSubgraphNode
from functools import partial
from ...core.graphs.subgraph_def import SubgraphDef, SubgraphNotFoundError, SubgraphCycleError
from .base_builder import Ok, Err, OkSubgraph, BaseBuilder
from dataclasses import dataclass
from ...dev.nodes.map.reference import SubgraphReferenceNode
from app.workflow_engine.dev.nodes.base import BaseNode

@dataclass
class OkGraph(Ok):
    subgraphs: dict[str, SubgraphDef]
    all_nodes: dict[str, type[BaseNode]]

class GraphBuilder(BaseBuilder):
    def __init__(self, func, ref_check_func, user_nodes_dict):
        super().__init__("Graph", ref_check_func=ref_check_func, user_nodes_dict=user_nodes_dict)
        self._get_subgraph_def: partial[SubgraphDef] = func

    def define_internal_mapping(self, _seen: tuple[str, ...]) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        for node_id, node_def in self._nodes.items():
            node_cls = self.resolve_node(node_def.type)
            if issubclass(node_cls, BaseSubgraphNode):
                if node_def.config["subgraph_id"] not in self._all_subgraph_defs:
                    sub_builder, subgraph_def_bindings = self.build_subgraph(node_def,_seen)
                    result = sub_builder.validate_with_errors(_seen + (node_def.config["subgraph_id"],))
                    self._warnings.extend(sub_builder._warnings)
                    match result:
                        case OkSubgraph(schema, mapping):
                            self._all_input_schemas[node_id] = schema.external_input_ports # node_id.port is the name of the port
                            self._all_output_schemas[node_id] = schema.external_output_slots
                            subgraph_def = SubgraphDef(nodes=sub_builder._nodes, edges=sub_builder._edges, resources=subgraph_def_bindings, mapping=mapping, sub_schema=schema)
                            self._all_subgraph_defs[node_def.config["subgraph_id"]] = subgraph_def

                        case Err(err):
                            return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err]) 
                else:
                    subgraph_def = self._all_subgraph_defs[node_def.config["subgraph_id"]]
                    self._all_input_schemas[node_def.id] = subgraph_def.sub_schema.external_input_ports
                    self._all_output_schemas[node_def.id] = subgraph_def.sub_schema.external_output_slots

                    errs = self.validate_recursive_node_bindings(node_def, _seen)
                    match errs:
                        case Err(errors):
                            return Err(errors)
                      
            elif issubclass(node_cls, SubgraphReferenceNode):
                # the ref node has its own (static) contract — register its ports so the
                # shared validate loop can check the edge into the map's "subgraph" port 
                if node_def.config["subgraph_id"] not in self._all_subgraph_defs:
                    match self._handle_subgraph_ref_node(node_id=node_id, node_def=node_def, node_type=node_cls, _seen=_seen):
                        case Err(err):
                            return Err(err)
                else:
                    subgraph_def = self._all_subgraph_defs[node_def.config["subgraph_id"]]
                    self._map_type_dict[node_id] = next(iter(subgraph_def.sub_schema.external_output_slots.values()))
                    self._all_input_schemas[node_id] = node_cls.contract.input_ports
                    self._all_output_schemas[node_id] = node_cls.contract.output_slots
                    errs = self.validate_recursive_node_bindings(node_def, _seen)
                    match errs:
                        case Err(errors):
                            return Err(errors)     
            else:
                self._all_input_schemas[node_id] = node_cls.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_cls.contract.output_slots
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
            errors.append(msg)
        # Sinks declare no output slots (their terminal payload travels out-of-band),
        # so output_satisfied is empty for them and this never fires.
        if unconnected_out:
            msg = f"Node '{node_id}' ({node_def.type}): unconnected output slots {unconnected_out}"
            errors.append(msg)

    def endpoint_check(self, t: bool, s: bool, errors:list[str]):
        if not t:
            msg = "No trigger node found in graph"
            errors.append(msg)
        if not s:
            msg = "No sink node found in graph"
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