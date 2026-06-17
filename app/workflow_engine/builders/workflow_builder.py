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

class GraphBuilder:
    def __init__(self, name: str):
        self.name = name
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []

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
    
    def validate_with_errors(self) -> list[str]:
        """
        Full scan — collects every problem and returns them as strings. Empty list means valid.
            AI could not make logic but only preetify the code and strandardise error messages
        """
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
            contract         = resolve(node_def.type).contract
            input_port_contracts = contract.input_ports
            output_slot_contracts        = contract.output_slots

            if contract.config_schema is not None and not issubclass(resolve(node_def.type), (BaseUserNode, BaseFileNode, BaseCloudSinkNode)): # if it is user no need to check for config because it will not be there
                try:
                    contract.config_schema.model_validate(node_def.config)
                except ValidationError as e:
                    msg = (f"Node '{node_id}' ({node_def.type}): config invalid — "
                           f"{[err['msg'] for err in e.errors()]}")
                    print(f"GraphBuilder Error {msg}")
                    errors.append(msg)

            input_satisfied:  dict[str, bool] = {port: False for port in input_port_contracts}
            output_satisfied: dict[str, bool] = {slot: False for slot in output_slot_contracts}

            is_sink = issubclass(resolve(node_def.type), BaseSinkNode)
            if issubclass(resolve(node_def.type), BaseTriggerNode):
                t = True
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
                    from_slot_contracts = resolve(from_node.type).contract.output_slots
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
                    if edge_def.to_port not in resolve(to_node.type).contract.input_ports:
                        continue  # invalid port caught when processing to_node

                    input_contract = resolve(to_node.type).contract.input_ports[edge_def.to_port]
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
            # A sink's output slots are terminal payloads (the message shown in the
            # frontend / printed to terminal), not graph edges — so they're never
            # "connected" and must not be flagged as unconnected.
            if unconnected_out and not is_sink:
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