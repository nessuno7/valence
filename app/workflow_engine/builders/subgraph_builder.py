from ..core.subgraph_def import SubgraphDef, SubgraphSchema, InputKey, OutputKey, InternalMapping, SubgraphNotFoundError, SubgraphMappingNotSavedError, SubgraphCycleError
from ..core.node import NodeDef
from ..core.edge import EdgeDef
from ..nodes.trigger import BaseTriggerNode
from ..nodes.sink import BaseSinkNode, BaseCloudSinkNode
from ..nodes.user import BaseUserNode
from ..nodes.subgraph import BaseSubgraphNode
from ..nodes.registry import resolve
from pydantic import ValidationError
from ..core.graph_meta import GraphMeta
from ..nodes.file import BaseFileNode
from dataclasses import dataclass
from functools import partial
from pydantic import BaseModel

@dataclass
class Ok:
    schema: SubgraphSchema
    mapping: InternalMapping

@dataclass
class Err:
    errors: list[str]

class SubgraphBuilder:
    def __init__(self, name: str, func):
        self.name = name
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []
        self._subgraph_schema: SubgraphSchema = SubgraphSchema() # TODO: check if this works
        self._internal_mapping: InternalMapping = InternalMapping()
        self._get_subgraph_def: partial[SubgraphDef] = func
        self._all_input_schemas: dict[str, dict[str, type[BaseModel]]] = {} # dict {node_id : {port: schema}}
        self._all_output_schemas: dict[str, dict[str, type[BaseModel]]] = {}

    def add_node(self, id: str, type: str, config: dict = {}) -> "SubgraphBuilder":
        self._nodes[id] = NodeDef(id=id, type=type, config=config)
        return self

    def add_edge(self, from_node: str, from_slot: str, to_node: str, to_port: str) -> "SubgraphBuilder":
        self._edges.append(EdgeDef(
            from_node_id=from_node,
            from_slot=from_slot,
            to_node_id=to_node,
            to_port=to_port,
        ))
        return self

    def build(self) -> SubgraphDef:
        return SubgraphDef(
            nodes=self._nodes,
            edges=self._edges,
        )
    
    def get_file_nodes(self):
        return [
            node_id for node_id, node_def in self._nodes.items()
            if issubclass(resolve(node_def.type), BaseFileNode)
        ]
    
    def populate_subgraph_schema(self):
        for port_name, input_key in self._internal_mapping.internal_input_mapping.items(): # portname = "{node_id}.{port}"
            self._subgraph_schema.external_input_ports[port_name] = self._all_input_schemas[input_key.node_id][input_key.port]

        for slot_name, output_key in self._internal_mapping.internal_output_mapping.items():
            self._subgraph_schema.external_output_slots[slot_name] = self._all_output_schemas[output_key.node_id][output_key.slot]


    def define_internal_mapping(self, _seen) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        for node_id, node_def in self._nodes.items():
            node_type = resolve(node_def.type)
            if issubclass(node_type, BaseSubgraphNode):
                sid = node_def.config["subgraph_id"]
                if sid in _seen:                                   # ← it's an ancestor of itself
                    # _seen is the ordered path of ancestors; slice from the first
                    # occurrence of sid to get the exact loop (excludes ancestors
                    # that aren't part of the cycle).
                    raise SubgraphCycleError(list(_seen[_seen.index(sid):]) + [sid])
                nested_sub = self._get_subgraph_def(sid)
                if nested_sub is None:
                    raise SubgraphNotFoundError(sid)

                sub_builder = SubgraphBuilder("_", self._get_subgraph_def) # recursing now to find the actual mapping
                sub_builder._edges = nested_sub.edges
                sub_builder._nodes = nested_sub.nodes

                match sub_builder.validate_with_errors(_seen + (sid,)):
                    case Ok(schema, _):
                        self._all_input_schemas[node_id] = schema.external_input_ports # node_id.port is the name of the port
                        self._all_output_schemas[node_id] = schema.external_output_slots
                        input_ports = {port: False for port in schema.external_input_ports.keys()}
                        output_slots = {slot: False for slot in schema.external_output_slots.keys()}

                    case Err(err):
                        return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err])
                
            else:
                input_ports = {port: False for port in node_type.contract.input_ports.keys()}
                output_slots = {port: False for port in node_type.contract.output_slots.keys()}
                self._all_input_schemas[node_id] = node_type.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_type.contract.output_slots

            for edge_def in self._edges:
                if edge_def.to_node_id == node_id:
                    input_ports[edge_def.to_port] = True
                elif edge_def.from_node_id == node_id:
                    output_slots[edge_def.from_slot] = True
            
            for p, ok in input_ports.items(): # TODO: remebr that the acual node_id is the first one t the left, in nested graphs they get appended like this node1.node2.node3.defualt
                if not ok:
                    # add unconnected ports to the internal
                    self._internal_mapping.internal_input_mapping[f"{node_id}.{p}"] = InputKey(node_id=node_id, port=p)
            for s, ok in output_slots.items():
                if not ok:
                    # add unconnected slot to the Subgraph schema
                    self._internal_mapping.internal_output_mapping[f"{node_id}.{s}"] = OutputKey(node_id=node_id, slot=s)

        self.populate_subgraph_schema()
        return None
        

    def prune_dead_edges(self) -> list[EdgeDef]:
        """Drop edges wired to a port/slot that no longer exists — e.g. a referenced
        subgraph changed its boundary, leaving an edge pointing at a vanished port.
        The canvas can't render such an edge, so it's invisible deadweight the user
        can't remove. Mutates self._edges; returns the removed edges.

        No-op unless every node's ports were resolved into the schema maps (i.e.
        validation didn't short-circuit on a cycle / missing subgraph) — otherwise we
        can't tell a dead edge from one whose endpoint we simply never resolved.
        Call after validate_with_errors / define_internal_mapping."""
        if not (self._all_input_schemas.keys() >= self._nodes.keys()
                and self._all_output_schemas.keys() >= self._nodes.keys()):
            return []
        kept: list[EdgeDef] = []
        removed: list[EdgeDef] = []
        for e in self._edges:
            out = self._all_output_schemas.get(e.from_node_id, {})
            inp = self._all_input_schemas.get(e.to_node_id, {})
            if e.from_slot in out and e.to_port in inp:
                kept.append(e)
            else:
                removed.append(e)
        self._edges = kept
        return removed

    def validate_with_errors(self, _seen: tuple[str, ...] = ()) -> Ok | Err:
        """
        Full scan — collects every problem and returns them as strings. Empty list means valid.
            AI could not make logic but only preetify the code and strandardise error messages
        """

        # recursive_schema_population raises SubgraphNotFoundError / SubgraphMappingNotSavedError
        # when a nested subgraph is missing or was saved without a mapping. Those are hard
        # errors, not validation findings — let them propagate; do NOT continue validating.
        
        match self.define_internal_mapping(_seen):
            case Err(err):
                return Err(err)

        errors = []
        t = False
        s = False

        graph_meta = GraphMeta(self.build())
        invalid_cycles= graph_meta.find_invalid_cycles()

        for cycle in invalid_cycles:
            msg = (f"Invalid cycle — no loop node properly drives it "
                f"(needs 'continue'->cycle, 'loop'<-cycle, 'start'<-outside, 'break'->outside): "
                f"{' → '.join(cycle)} → {cycle[0]}")
            print(f"SubgraphBuilder Error {msg}")
            errors.append(msg)

        for node_id, node_def in self._nodes.items():
            
            input_port_contracts = self._all_input_schemas[node_id]
            output_slot_contracts = self._all_output_schemas[node_id]

            if not issubclass(resolve(node_def.type), (BaseUserNode, BaseFileNode, BaseCloudSinkNode, BaseSubgraphNode)):
                # if it is user no need to check for config because it will not be there
                # also not allow subgraphs because it has no contract
                # config_schema None means the node takes no config, nothing to validate
                config_schema = resolve(node_def.type).contract.config_schema
                if config_schema is not None:
                    try:
                        config_schema.model_validate(node_def.config)
                    except ValidationError as e:
                        msg = (f"Node '{node_id}' ({node_def.type}): config invalid — "
                               f"{[err['msg'] for err in e.errors()]}")
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)

            input_satisfied:  dict[str, bool] = {port: False for port in input_port_contracts}
            output_satisfied: dict[str, bool] = {slot: False for slot in output_slot_contracts}

            
            if issubclass(resolve(node_def.type), BaseSinkNode):
                self._internal_mapping.terminal_outputs.add(node_id)
                s = True
            if issubclass(resolve(node_def.type), BaseTriggerNode):
                t = True

            for edge_def in self._edges:
                if edge_def.to_node_id == node_id:
                    port = edge_def.to_port
                    if port not in input_port_contracts:
                        msg = (f"Edge → '{node_id}': port '{port}' does not exist on "
                               f"'{node_def.type}' (valid: {list(input_port_contracts)})")
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)
                        continue

                    from_node       = self._nodes[edge_def.from_node_id]
                    # use the pre-resolved schema maps (handles subgraph nodes, which have no .contract)
                    from_slot_contracts = self._all_output_schemas[edge_def.from_node_id]
                    if edge_def.from_slot not in from_slot_contracts:
                        continue  # invalid slot reported when processing from_node's outbound edges
                    output_contract = from_slot_contracts[edge_def.from_slot]
                    if output_contract is not input_port_contracts[port]:
                        msg = (f"Edge '{edge_def.from_node_id}'→'{node_id}' "
                               f"(slot '{edge_def.from_slot}' → port '{port}'): "
                               f"schema mismatch — {from_node.type} outputs "
                               f"{output_contract.__name__} but {node_def.type} "
                               f"expects {input_port_contracts[port].__name__}")
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)
                    else:
                        input_satisfied[port] = True

                elif edge_def.from_node_id == node_id:
                    slot = edge_def.from_slot
                    if slot not in output_slot_contracts:
                        msg = (f"Edge '{node_id}' →: slot '{slot}' does not exist on "
                               f"'{node_def.type}' (valid: {list(output_slot_contracts)})")
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)
                        continue

                    to_node = self._nodes[edge_def.to_node_id]
                    # use the pre-resolved schema maps (handles subgraph nodes, which have no .contract)
                    to_port_contracts = self._all_input_schemas[edge_def.to_node_id]
                    if edge_def.to_port not in to_port_contracts:
                        continue  # invalid port caught when processing to_node

                    input_contract = to_port_contracts[edge_def.to_port]
                    if output_slot_contracts[edge_def.from_slot] is not input_contract:
                        msg = (f"Edge '{node_id}'→'{edge_def.to_node_id}' "
                               f"(slot '{slot}' → port '{edge_def.to_port}'): "
                               f"schema mismatch — {node_def.type} outputs "
                               f"{output_slot_contracts[edge_def.from_slot].__name__} but {to_node.type} "
                               f"expects {input_contract.__name__}")
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)
                    else:
                        output_satisfied[slot] = True


            # double chekc the empty ports are in the mapping
            for port, ok in input_satisfied.items():
                if not ok:
                    if f"{node_id}.{port}" not in self._subgraph_schema.external_input_ports.keys():
                        msg = f"Node: {node_id}, Input Port: {port} in subgraph is not satisfied"
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)
            
            for slot, ok in output_satisfied.items():
                if not ok:
                    if f"{node_id}.{slot}" not in self._subgraph_schema.external_output_slots.keys():
                        msg = f"Node: {node_id}, Output Slot: {slot} in subgraph is not satisfied"
                        print(f"SubgraphBuilder Error {msg}")
                        errors.append(msg)

        # allow for subgraph builder to have sinks and triggers
        # if t:
        #    msg = "Trigger are not allowed in subgrahs"
        #    print(f"SubgraphBuilder Error {msg}")
        #    errors.append(msg)
        # if s:
        #    msg = "Sink are not allowed in subgraphs"
        #    print(f"SubgraphBuilder Error {msg}")
        #    errors.append(msg)

        if not t and not self._subgraph_schema.external_input_ports: # chck that there is at last something that can start the graph
            msg = "The subgraph has no trigger or external start"
            print(f"SubgraphBuilder Error: {msg}")
            errors.append(msg)
        if not s and not self._subgraph_schema.external_output_slots:
            msg = "The subgraph has no sink or external output"
            print(f"SubgraphBuilder Error: {msg}")
            errors.append(msg)

        if errors:
            return Err(errors)
        else:
            return Ok(self._subgraph_schema, self._internal_mapping)

    def validate(self) -> bool:
        match self.validate_with_errors():
            case Err(errors):
                return False
            case Ok(_, _):
                return True