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
from ..nodes.trigger import BaseTriggerNode
from ..nodes.sink import BaseSinkNode, BaseCloudSinkNode
from ..nodes.user import BaseUserNode
from ..nodes.registry import resolve
from pydantic import ValidationError
from ..core.graph_meta import GraphMeta
from ..nodes.file import BaseFileNode
from pydantic import BaseModel
from ..nodes.subgraph import BaseSubgraphNode
from .subgraph_builder import SubgraphBuilder, Ok, Err
from functools import partial
from ..core.subgraph_def import SubgraphDef, SubgraphNotFoundError, SubgraphMappingNotSavedError, SubgraphCycleError

class GraphBuilder:
    def __init__(self, name: str, func):
        self.name = name
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []
        self._get_subgraph_def: partial[SubgraphDef] = func
        self._all_input_schemas: dict[str, dict[str, type[BaseModel]]] = {} # dict {node_id : {port: schema}}
        self._all_output_schemas: dict[str, dict[str, type[BaseModel]]] = {}

    def add_node(self, id: str, type: str, config: dict = {}) -> "GraphBuilder":
        self._nodes[id] = NodeDef(id=id, type=type, config=config)
        return self

    def add_edge(self, from_node: str, from_slot: str, to_node: str, to_port: str) -> "GraphBuilder":
        self._edges.append(EdgeDef(
            from_node_id=from_node,
            from_slot=from_slot,
            to_node_id=to_node,
            to_port=to_port,
        ))
        return self

    def build(self) -> GraphDef:
        return GraphDef(
            nodes=self._nodes,
            edges=self._edges,
        )
    
    def get_file_nodes(self):
        return [
            node_id for node_id, node_def in self._nodes.items()
            if issubclass(resolve(node_def.type), BaseFileNode)
        ] 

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
                    case Err(err):
                        return Err([f"subgraph node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): {m}" for m in err])                
            else:
                self._all_input_schemas[node_id] = node_type.contract.input_ports # consider savng the types of subgrphs edge on db or under dict for nodes UX
                self._all_output_schemas[node_id] = node_type.contract.output_slots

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

    def validate_with_errors(self) -> list[str]:
        """
        Full scan — collects every problem and returns them as strings. Empty list means valid.
            AI could not make logic but only preetify the code and strandardise error messages
        """
        # recursive_schema_population raises SubgraphNotFoundError / SubgraphMappingNotSavedError
        # when a nested subgraph is missing or was saved without a mapping. Those are hard
        # errors, not validation findings — let them propagate; do NOT continue validating.
        # Cycle / missing-subgraph are serious config errors — they short-circuit
        # and are surfaced alone (caught here at the top, since GraphBuilder is never
        # recursive). The recursive SubgraphBuilder keeps raising them untouched.
        try:
            match self.define_internal_mapping(()):
                case Err(err):
                    return err
        except SubgraphCycleError as e:
            return [f"Subgraph cycle: {' -> '.join(e.cycle)}"]
        except SubgraphNotFoundError as e:
            return [f"Subgraph '{e.subgraph_id}' is missing — it may have been deleted"]

        errors = []
        t = False
        s = False

        graph_meta = GraphMeta(self.build())
        invalid_cycles= graph_meta.find_invalid_cycles()

        for cycle in invalid_cycles:
            msg = (f"Invalid cycle — no loop node properly drives it "
                f"(needs 'continue'->cycle, 'loop'<-cycle, 'start'<-outside, 'break'->outside): "
                f"{' → '.join(cycle)} → {cycle[0]}")
            print(f"GraphBuilder Error {msg}")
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

            is_sink = issubclass(resolve(node_def.type), BaseSinkNode)
            if issubclass(resolve(node_def.type), BaseTriggerNode):
                t = True
            elif issubclass(resolve(node_def.type), BaseSubgraphNode):
                # A subgraph node has no contract; its ports come from the nested
                # boundary. A valid subgraph is guaranteed to have an internal
                # trigger OR external input ports (and an internal sink OR external
                # output slots). So empty external ports/slots ⇒ the subgraph is
                # self-starting / self-terminating and satisfies the graph's
                # trigger/sink requirement on its own (the runtime already runs it
                # this way via find_triggers + empty required_ports).
                if not input_port_contracts:
                    t = True
                if not output_slot_contracts:
                    s = True
            elif is_sink:
                s = True

            for edge_def in self._edges:
                if edge_def.to_node_id == node_id:
                    port = edge_def.to_port
                    if port not in input_port_contracts:
                        msg = (f"Edge → '{node_id}': port '{port}' does not exist on "
                               f"'{node_def.type}' (valid: {list(input_port_contracts)})")
                        print(f"GraphBuilder Error {msg}")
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
                        print(f"GraphBuilder Error {msg}")
                        errors.append(msg)
                    else:
                        input_satisfied[port] = True

                elif edge_def.from_node_id == node_id:
                    slot = edge_def.from_slot
                    if slot not in output_slot_contracts:
                        msg = (f"Edge '{node_id}' →: slot '{slot}' does not exist on "
                               f"'{node_def.type}' (valid: {list(output_slot_contracts)})")
                        print(f"GraphBuilder Error {msg}")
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
                        print(f"GraphBuilder Error {msg}")
                        errors.append(msg)
                    else:
                        output_satisfied[slot] = True

            unconnected_in  = [p for p, ok in input_satisfied.items()  if not ok]
            unconnected_out = [p for p, ok in output_satisfied.items() if not ok]
            if unconnected_in:
                msg = f"Node '{node_id}' ({node_def.type}): unconnected input ports {unconnected_in}"
                print(f"GraphBuilder Error {msg}")
                errors.append(msg)
            # Sinks declare no output slots (their terminal payload travels out-of-band),
            # so output_satisfied is empty for them and this never fires.
            if unconnected_out:
                msg = f"Node '{node_id}' ({node_def.type}): unconnected output slots {unconnected_out}"
                print(f"GraphBuilder Error {msg}")
                errors.append(msg)

        if not t:
            msg = "No trigger node found in graph"
            print(f"GraphBuilder Error {msg}")
            errors.append(msg)
        if not s:
            msg = "No sink node found in graph"
            print(f"GraphBuilder Error {msg}")
            errors.append(msg)

        return errors

    def validate(self) -> bool:
        return not self.validate_with_errors()