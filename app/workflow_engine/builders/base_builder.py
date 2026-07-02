from ..core.graphs.graph_def import GraphDef
from ..core.node import NodeDef
from ..core.edge import EdgeDef
from ..nodes.core.trigger import BaseTriggerNode
from ..nodes.core.sink import BaseSinkNode
from ..nodes.map.map import MapNode
from ..schemas.map_schema import Collection, SubgraphReference
from ..nodes.catalog.registry import resolve
from pydantic import ValidationError
from ..core.graphs.graph_meta import GraphMeta
from pydantic import BaseModel
from ..nodes.special.subgraph import BaseSubgraphNode
from ..core.graphs.subgraph_def import SubgraphNotFoundError, SubgraphCycleError
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import partial

@dataclass
class Ok:
    ...

@dataclass
class Err:
    errors: list[str]

class BaseBuilder(ABC):
    def __init__(self, type_name:str, ref_check_func):
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []
        self._all_input_schemas: dict[str, dict[str, type[BaseModel]]] = {} # dict {node_id : {port: schema}}
        self._all_output_schemas: dict[str, dict[str, type[BaseModel]]] = {}
        self._type_name: str = type_name
        self._map_type_dict: dict[str, type[BaseModel]] = {} # node_id (of a map node), its Collection template type (output/input become Collection[T])
        self._check_binding: partial[bool] = ref_check_func # partial of ref_exists(db=db, user_id=user_id)

    def add_node(self, id: str, type: str, config: dict = {}) -> "BaseBuilder":
        self._nodes[id] = NodeDef(id=id, type=type, config=config)
        return self

    def add_edge(self, from_node: str, from_slot: str, to_node: str, to_port: str) -> "BaseBuilder":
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
            resources={},  # builder does structural/topo analysis only; resources play no part
        )
    
    def build_subgraph(self, node_def: NodeDef, _seen):
        # Lazy import: BaseBuilder is the base class of SubgraphBuilder, so importing
        # it at module top-level creates a base↔subclass import cycle.
        from .subgraph_builder import SubgraphBuilder
        sid = node_def.config["subgraph_id"]
        if sid in _seen:                                   # ← it's an ancestor of itself
            # _seen is the ordered path of ancestors; slice from the first
            # occurrence of sid to get the exact loop (excludes ancestors
            # that aren't part of the cycle).
            raise SubgraphCycleError(list(_seen[_seen.index(sid):]) + [sid])
        nested_sub = self._get_subgraph_def(sid)
        if nested_sub is None:
            raise SubgraphNotFoundError(sid)

        sub_builder = SubgraphBuilder(func=self._get_subgraph_def, ref_check_func=self._check_binding) # recursing now to find the actual mapping
        sub_builder._edges = nested_sub.edges
        sub_builder._nodes = nested_sub.nodes
        return sub_builder
    
    def _handle_map_schema(self) -> "Err | None":
        for node_id, schema in self._map_type_dict.items():
            for edge_def in self._edges:
                if edge_def.from_node_id == node_id: # find edge that exit from the subgraph ref
                    if issubclass(resolve(self._nodes[edge_def.to_node_id].type), MapNode): # if the edge is a map node
                        self._all_input_schemas[edge_def.to_node_id] = {"collection": Collection[schema], "subgraph": SubgraphReference}
                        self._all_output_schemas[edge_def.to_node_id] = {"collection": Collection[schema]}
                    else:
                        return Err([f"Subgraph reference node '{node_id}' can only connect to a map node, "
                                    f"but '{edge_def.from_slot}' is wired to '{edge_def.to_node_id}' "
                                    f"({self._nodes[edge_def.to_node_id].type})"])
        return None

    @abstractmethod
    def define_internal_mapping(self, _seen) -> None | Err: # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        ...

    def prune_dead_edges(self) -> list[EdgeDef]:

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
    
    def _flag_invalid_cycles(self, errors: list[str]):
        graph_meta = GraphMeta(self.build())
        invalid_cycles= graph_meta.find_invalid_cycles()

        for cycle in invalid_cycles:
            msg = (f"Invalid cycle — no loop node properly drives it "
                f"(needs 'continue'->cycle, 'loop'<-cycle, 'start'<-outside, 'break'->outside): "
                f"{' → '.join(cycle)} → {cycle[0]}")
            print(f"{self._type_name} Error {msg}")
            errors.append(msg)
    
    @abstractmethod
    def _recursive_schema_population(self, _seen) -> Err | None:
        ...

    @abstractmethod
    def _input_satisfied(self, node_id:str, node_def:NodeDef, input_satisfied: dict[str, bool], output_satisfied: dict[str, bool], errors: list[str]):
        ...

    @abstractmethod
    def endpoint_check(self, t: bool, s: bool, errors:list[str]):
        ...

    @abstractmethod
    def return_error(self, errors) -> Err | Ok:
        ...

    def _validate_node_bindings(self, node_def: NodeDef, errors: list[str]):
        if not node_def.bindings:
            return                                         # no bindings → nothing to check (fast path)
        # Named slots the node actually consumes (alias -> kind); the frontend picker
        # only offers these, so a binding for any other alias is a real mistake.
        declared = resolve(node_def.type).binding_kinds
        for alias, resource_ref in node_def.bindings.items():
            # 1. alias must be a declared slot on this node
            if alias not in declared:
                errors.append(f"node '{node_def.id}' has no binding slot '{alias}'")
                continue
            # 2. the bound resource's kind must match the slot's declared kind
            if resource_ref.kind != declared[alias]:
                errors.append(
                    f"node '{node_def.id}' slot '{alias}' expects kind '{declared[alias]}', "
                    f"got '{resource_ref.kind}'"
                )
                continue
            # 3. the referenced credential must exist for this user
            try:
                if not self._check_binding(resource_ref):
                    errors.append(f"No resource saved with of kind {resource_ref.kind} and alias {alias}")
            except KeyError as e:
                errors.append(str(e))


    def validate_with_errors(self, _seen: tuple[str, ...] = ()):
        """
        Full scan — collects every problem. The concrete builder's return_error()
        shapes the result: GraphBuilder returns a plain list[str] (empty == valid),
        SubgraphBuilder returns OkSubgraph (carrying schema + mapping) / Err.

        _recursive_schema_population may raise SubgraphNotFoundError / SubgraphCycleError
        when a nested subgraph is missing or forms a cycle. Those are hard errors, not
        validation findings — let them propagate; do NOT continue validating.
        """

        match self._recursive_schema_population(_seen):
            case Err(err):
                return Err(err)

        errors = []
        t = False
        s = False

        self._flag_invalid_cycles(errors=errors)

        for node_id, node_def in self._nodes.items():
            self._validate_node_bindings(node_def, errors)

            node_class = resolve(node_def.type)            
            input_port_contracts = self._all_input_schemas[node_id]
            output_slot_contracts = self._all_output_schemas[node_id]

            if node_class.validate_config_at_build:
                # False ⇒ config is runtime-provided (user), server-seeded
                # (file / cloud sink), or the node has no contract (subgraph).
                # config_schema None means the node takes no config, nothing to validate.
                config_schema = node_class.contract.config_schema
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
            
            if issubclass(node_class, BaseSinkNode):
                s = True
            if issubclass(node_class, BaseTriggerNode):
                t = True
            if issubclass(node_class, BaseSubgraphNode):
                # check that a subgraph is a trigger or node
                if not input_port_contracts:
                    t = True
                if not output_slot_contracts:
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

            self._input_satisfied(
                node_id=node_id,
                node_def=node_def,
                input_satisfied=input_satisfied,
                output_satisfied=output_satisfied,
                errors=errors
            )

        self.endpoint_check(
            t=t,
            s=s,
            errors=errors
        )

        return self.return_error(errors)

    @abstractmethod
    def validate(self) -> bool:
        ...