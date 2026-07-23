from ...core.graphs.subgraph_def import SubgraphDef, SubgraphSchema, InputKey, OutputKey, InternalMapping
from ...core.node import NodeDef
from ...dev.nodes.special.subgraph import BaseSubgraphNode
from functools import partial
from .base_builder import Ok, Err, OkSubgraph, BaseBuilder
from ...dev.nodes.map.reference import SubgraphReferenceNode


class SubgraphBuilder(BaseBuilder):
    def __init__(self, func, ref_check_func, user_nodes_dict):
        super().__init__("Subgraph", ref_check_func=ref_check_func, user_nodes_dict=user_nodes_dict)
        self._subgraph_schema: SubgraphSchema = SubgraphSchema()
        self._internal_mapping: InternalMapping = InternalMapping()
        self._get_subgraph_def: partial[SubgraphDef] = func # function to fetch the subgraph definition from db

    def populate_subgraph_schema(self):
        for port_name, input_key in self._internal_mapping.internal_input_mapping.items(): # portname = "{node_id}.{port}"
            self._subgraph_schema.external_input_ports[port_name] = self._all_input_schemas[input_key.node_id][input_key.port]

        for slot_name, output_key in self._internal_mapping.internal_output_mapping.items():
            self._subgraph_schema.external_output_slots[slot_name] = self._all_output_schemas[output_key.node_id][output_key.slot]


    def define_internal_mapping(self, _seen: tuple[str, ...]) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        for node_id, node_def in self._nodes.items():
            node_cls = self.resolve_node(node_def.type)
            if issubclass(node_cls, BaseSubgraphNode):
                if node_def.config["subgraph_id"] not in self._all_subgraph_defs:
                    sub_builder,subgraph_def_bindings = self.build_subgraph(node_def,_seen)
                    result = sub_builder.validate_with_errors(_seen + (node_def.config["subgraph_id"],))
                    self._warnings.extend(sub_builder._warnings)
                    match result:
                        case OkSubgraph(schema, mapping):
                            self._all_input_schemas[node_id] = schema.external_input_ports # node_id.port is the name of the port
                            self._all_output_schemas[node_id] = schema.external_output_slots

                            subgraph_def = SubgraphDef(nodes=sub_builder._nodes, edges=sub_builder._edges, resources=subgraph_def_bindings, mapping=mapping, sub_schema=schema)
                            self._all_subgraph_defs[node_def.config["subgraph_id"]] = subgraph_def

                            input_ports = {port: False for port in schema.external_input_ports.keys()}
                            output_slots = {slot: False for slot in schema.external_output_slots.keys()}

                        case Err(err):
                            return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err])
                else:
                    subgraph_def = self._all_subgraph_defs[node_def.config["subgraph_id"]]
                    input_ports = {port: False for port in subgraph_def.sub_schema.external_input_ports.keys()}
                    output_slots = {slot: False for slot in subgraph_def.sub_schema.external_output_slots.keys()}
                    self._all_input_schemas[node_def.id] = subgraph_def.sub_schema.external_input_ports
                    self._all_output_schemas[node_def.id] = subgraph_def.sub_schema.external_output_slots

                    errs = self.validate_recursive_node_bindings(node_def, _seen)
                    match errs:
                        case Err(errors):
                            return Err(errors)
            elif issubclass(node_cls, SubgraphReferenceNode):
                # the ref node has its own (static) contract — register its ports + connectivity
                # so the shared validate loop and the boundary detection below see it
                input_ports = {port: False for port in node_cls.contract.input_ports}
                output_slots = {slot: False for slot in node_cls.contract.output_slots}
                if node_def.config["subgraph_id"] not in self._all_subgraph_defs:
                    match self._handle_subgraph_ref_node(node_id=node_id, node_def=node_def, node_type=node_cls, _seen=_seen):
                        case Err(err):
                            return Err(err)
                else:
                    subgraph_def = self._all_subgraph_defs[node_def.config["subgraph_id"]]
                    # re-register the map element type: map_contract is Collection[T] (raw
                    # TypeVar); _handle_map_schema parametrises the driven map node from this.
                    self._map_type_dict[node_id] = next(iter(subgraph_def.sub_schema.external_output_slots.values()))
                    self._all_input_schemas[node_id] = node_cls.contract.input_ports
                    self._all_output_schemas[node_id] = node_cls.contract.output_slots
                    errs = self.validate_recursive_node_bindings(node_def, _seen)
                    match errs:
                        case Err(errors):
                            return Err(errors)
            else:
                input_ports = {port: False for port in node_cls.contract.input_ports.keys()}
                output_slots = {port: False for port in node_cls.contract.output_slots.keys()}
                self._all_input_schemas[node_id] = node_cls.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_cls.contract.output_slots


            if node_id in self._to_node_edges:
                edge_def_list = self._to_node_edges[node_id]
                for edge_def in edge_def_list:
                    input_ports[edge_def.to_port] = True
            if node_id in self._from_node_edges:
                edge_def_list = self._from_node_edges[node_id]
                for edge_def in edge_def_list:
                    output_slots[edge_def.from_slot] = True
            
            for p, ok in input_ports.items():
                if not ok:
                    # add unconnected ports to the internal
                    self._internal_mapping.internal_input_mapping[f"{node_id}.{p}"] = InputKey(node_id=node_id, port=p)
            for s, ok in output_slots.items():
                if not ok:
                    # add unconnected slot to the Subgraph schema
                    self._internal_mapping.internal_output_mapping[f"{node_id}.{s}"] = OutputKey(node_id=node_id, slot=s)

        # Resolve any map node's dynamic ports (Collection[T] → Collection[<element>])
        # BEFORE snapshotting the boundary. A map node whose `collection` port/slot is
        # left unconnected is exposed on the subgraph boundary; if we populate first,
        # that boundary captures the unparametrised Collection[T] and the element type
        # leaks away (breaking map-in-map). _handle_map_schema rewrites the map node's
        # entries in _all_*_schemas, which populate_subgraph_schema then reads.
        if (err := self._handle_map_schema()) is not None:
            return err
        self.populate_subgraph_schema()
        return None
    
    def _recursive_schema_population(self, _seen: tuple[str, ...]) -> Err | None:
         match self.define_internal_mapping(_seen):
            case Err(err):
                return Err(err)
            case None:
                return None

    def _input_satisfied(self, node_id: str, node_def: NodeDef, input_satisfied: dict[str, bool], output_satisfied: dict[str, bool], errors: list[str]):
        for port, ok in input_satisfied.items():
            if not ok:
                if f"{node_id}.{port}" not in self._subgraph_schema.external_input_ports.keys():
                    msg = f"Node: {node_id}, Input Port: {port} in subgraph is not satisfied"
                    errors.append(msg)
        
        for slot, ok in output_satisfied.items():
            if not ok:
                if f"{node_id}.{slot}" not in self._subgraph_schema.external_output_slots.keys():
                    msg = f"Node: {node_id}, Output Slot: {slot} in subgraph is not satisfied"
                    errors.append(msg)
    
    def endpoint_check(self, t: bool, s: bool, errors:list[str]):
        if not t and not self._subgraph_schema.external_input_ports: # chck that there is at last something that can start the graph
            msg = "The subgraph has no trigger or external start"
            errors.append(msg)
        if not s and not self._subgraph_schema.external_output_slots:
            msg = "The subgraph has no sink or external output"
            errors.append(msg)

    def return_error(self, errors) -> Err | Ok:
        if errors:
            return Err(errors)
        else:
            return OkSubgraph(self._subgraph_schema, self._internal_mapping)

    def validate(self) -> bool:
        match self.validate_with_errors():
            case Err(_):
                return False
            case OkSubgraph(_, _):
                return True