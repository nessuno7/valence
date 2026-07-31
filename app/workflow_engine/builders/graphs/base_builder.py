from ...core.graphs.graph_def import GraphDef
from ...core.node import NodeDef
from ...core.edge import EdgeDef
from ...core.binding import ResourceRef, GRAPH_DEFAULT_BINDINGS
from ...dev.nodes.core.trigger import BaseTriggerNode
from ...dev.nodes.core.sink import BaseSinkNode
from ...dev.nodes.map.map import MapNode
from ...dev.map_schemas import Collection, SubgraphReference
from pydantic import ValidationError
from ...core.graphs.graph_meta import GraphMeta
from pydantic import BaseModel
from ...dev.nodes.special.subgraph import BaseSubgraphNode
from ...core.graphs.subgraph_def import (
    SubgraphNotFoundError,
    SubgraphCycleError,
    SubgraphSchema,
    InternalMapping,
)
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import partial
from typing import Any, get_origin, get_args
from app.workflow_engine.core.graphs.subgraph_def import SubgraphDef
from ...dev.nodes.base import BaseNode
from ...dev.nodes.map.reference import SubgraphReferenceNode


def _ann_name(t: "type[Any] | Any") -> str:
    """Display name for an annotation. Models/scalars have __name__; generic
    aliases (list[int], dict[str, int]) don't, so fall back to str()."""
    return getattr(t, "__name__", str(t))


@dataclass
class Ok: ...


@dataclass
class Err:
    errors: list[str]


@dataclass
class OkSubgraph(Ok):
    schema: SubgraphSchema
    mapping: InternalMapping


class BaseBuilder(ABC):
    def __init__(self, type_name: str, ref_check_func, user_nodes_dict):
        self._nodes: dict[str, NodeDef] = {}
        self._edges: list[EdgeDef] = []
        self._bindings: dict[str, ResourceRef] = {}
        self._all_input_schemas: dict[
            str, dict[str, type[BaseModel]]
        ] = {}  # dict {node_id : {port: schema}}
        self._all_output_schemas: dict[str, dict[str, type[BaseModel]]] = {}
        self._type_name: str = type_name
        self._map_type_dict: dict[
            str, type[BaseModel]
        ] = {}  # node_id (of a map node), its Collection template type (output/input become Collection[T])
        self._check_binding: partial[bool] = (
            ref_check_func  # partial of ref_exists(db=db, user_id=user_id)
        )
        self._warnings: list[
            str
        ] = []  # non-blocking findings collected during validate_with_errors (read by the API alongside errors)
        self._nodes_dict: dict[str, type[BaseNode]] = user_nodes_dict
        self._to_node_edges: dict[str, list[EdgeDef]] = {}
        self._from_node_edges: dict[str, list[EdgeDef]] = {}

        # STATIC resources dicts for executor
        self._all_subgraph_defs: dict[str, SubgraphDef] = {}

    def add_node(self, id: str, type: str, config: dict | None = None) -> "BaseBuilder":
        self._nodes[id] = NodeDef(id=id, type=type, config=config or {})
        return self

    def add_edge(
        self, from_node: str, from_slot: str, to_node: str, to_port: str
    ) -> "BaseBuilder":
        self._edges.append(
            EdgeDef(
                from_node_id=from_node,
                from_slot=from_slot,
                to_node_id=to_node,
                to_port=to_port,
            )
        )
        return self

    def build(self) -> GraphDef:
        return GraphDef(
            nodes=self._nodes,
            edges=self._edges,
            resources={},  # builder does structural/topo analysis only; resources play no part
        )

    def _map_instance(self, ref_id: str) -> tuple[str, dict[str, ResourceRef]]:
        """(id, bindings) of the map node a subgraph_reference feeds — the runtime
        binding carrier (_start_map_node). A ref wires its single 'default' slot into
        exactly one map node's 'subgraph' port. A ref not yet wired to a map yields no
        bindings (the dangling edge is reported elsewhere)."""
        for edge in self._from_node_edges.get(ref_id, []):
            return edge.to_node_id, self._nodes[edge.to_node_id].bindings
        return ref_id, {}

    def build_subgraph(self, node_def: NodeDef, _seen) -> tuple:
        # Lazy import: BaseBuilder is the base class of SubgraphBuilder, so importing
        # it at module top-level creates a base↔subclass import cycle.
        from .subgraph_builder import SubgraphBuilder

        sid = node_def.config["subgraph_id"]
        if sid in _seen:  # ← it's an ancestor of itself
            # _seen is the ordered path of ancestors; slice from the first
            # occurrence of sid to get the exact loop (excludes ancestors
            # that aren't part of the cycle).
            raise SubgraphCycleError(list(_seen[_seen.index(sid) :]) + [sid])

        # A subgraph_reference node carries no runtime bindings of its own — at runtime
        # _start_map_node layers the MAP node's bindings, never the ref's. Mirror that
        # here so validation matches the executor: for a ref node the per-instance layer
        # is the map node it feeds (the ref's own bindings are ignored). A base_subgraph
        # node is its own runtime carrier, so it keeps using its own bindings.
        if issubclass(self.resolve_node(node_def.type), SubgraphReferenceNode):
            instance_id, instance_bindings = self._map_instance(node_def.id)
        else:
            instance_id, instance_bindings = node_def.id, node_def.bindings

        if sid in self._all_subgraph_defs:
            subgraph_def = self._all_subgraph_defs[sid]
            sub_builder = SubgraphBuilder(
                func=self._get_subgraph_def,
                ref_check_func=self._check_binding,
                user_nodes_dict=self._nodes_dict,
            )  # recursing now to find the actual mapping
            sub_builder._edges = subgraph_def.edges
            sub_builder._nodes = subgraph_def.nodes
            sub_builder._all_subgraph_defs = self._all_subgraph_defs
            own_resources = (
                subgraph_def.resources
            )  # the subgraph's OWN bindings (cache already holds own-only)
            subgraph_extra_bindings = own_resources | instance_bindings
        else:
            nested_sub = self._get_subgraph_def(sid)
            if nested_sub is None:
                raise SubgraphNotFoundError(sid)

            sub_builder = SubgraphBuilder(
                func=self._get_subgraph_def,
                ref_check_func=self._check_binding,
                user_nodes_dict=self._nodes_dict,
            )  # recursing now to find the actual mapping
            sub_builder._edges = nested_sub.edges
            sub_builder._nodes = nested_sub.nodes
            sub_builder._all_subgraph_defs = self._all_subgraph_defs
            own_resources = nested_sub.resources
            subgraph_extra_bindings = own_resources | instance_bindings

        for alias in subgraph_extra_bindings:
            if alias in self._bindings and alias in GRAPH_DEFAULT_BINDINGS:
                if subgraph_extra_bindings[alias] != self._bindings[alias]:
                    self._warnings.append(
                        f"subgraph node '{instance_id}': overrides inherited '{alias}' binding "
                        f"('{self._bindings[alias].id}' → '{subgraph_extra_bindings[alias].id}') — "
                        f"its nodes will use a different object store than the parent graph"
                    )

        sub_builder._bindings = self._bindings | subgraph_extra_bindings

        return sub_builder, own_resources

    def _base_model_validation(
        self,
        a: type[BaseModel],
        b: type[BaseModel],
        path: list[str],
        _seen: frozenset[type[Any]],
    ) -> bool:
        if a in _seen:  # cyclic model reference: consistent so far, stop descending
            return True
        _seen = _seen | {a}  # per-branch copy so sibling fields don't share the guard

        b_fields = dict(
            b.model_fields
        )  # consumed as matched; leftovers = fields on b but not a
        for field_name, field_info in a.model_fields.items():
            if field_name not in b_fields:
                path.append(f"{field_name} (missing on {b.__name__})")
                return False
            if not self._types_match(
                field_info.annotation, b_fields.pop(field_name).annotation, path, _seen
            ):
                path.append(field_name)
                return False

        if b_fields:
            path.append(f"{b.__name__} has extra field(s) {list(b_fields)}")
            return False
        return True

    def _normal_type_validation(
        self,
        type_a: type[Any],
        type_b: type[Any],
        path: list[str],
        _seen: frozenset[type[Any]],
    ) -> bool:
        origin_a, origin_b = get_origin(type_a), get_origin(type_b)
        if origin_a is not origin_b:  # must be both list, both dict, or both scalar
            path.append(f"{_ann_name(type_a)} ≠ {_ann_name(type_b)}")
            return False

        if origin_a is None:  # scalar (int, str, float, ...)
            if type_a is not type_b:
                path.append(f"{_ann_name(type_a)} ≠ {_ann_name(type_b)}")
                return False
            return True

        a_args, b_args = (
            get_args(type_a),
            get_args(type_b),
        )  # loop the container's type args
        if len(a_args) != len(b_args):
            path.append(f"{_ann_name(type_a)} ≠ {_ann_name(type_b)}")
            return False
        return all(self._types_match(i, j, path, _seen) for i, j in zip(a_args, b_args))

    def _types_match(
        self,
        a: type[Any],
        b: type[Any],
        path: list[str],
        _seen: frozenset[type[Any]] = frozenset(),
    ) -> bool:
        a_model = isinstance(a, type) and issubclass(a, BaseModel)
        b_model = isinstance(b, type) and issubclass(b, BaseModel)
        if a_model or b_model:
            if not (a_model and b_model):  # one is a model, the other isn't
                path.append(f"{_ann_name(a)} ≠ {_ann_name(b)}")
                return False
            return self._base_model_validation(a, b, path, _seen)
        return self._normal_type_validation(a, b, path, _seen)

    def _handle_map_schema(self) -> "Err | None":
        for node_id, schema in self._map_type_dict.items():
            if node_id in self._from_node_edges:
                edge_def_list = self._from_node_edges[node_id]
                for edge_def in edge_def_list:
                    if issubclass(
                        self.resolve_node(self._nodes[edge_def.to_node_id].type),
                        MapNode,
                    ):  # if the edge is a map node
                        self._all_input_schemas[edge_def.to_node_id] = {
                            "collection": Collection[schema],
                            "subgraph": SubgraphReference,
                        }
                        self._all_output_schemas[edge_def.to_node_id] = {
                            "collection": Collection[schema]
                        }
                    else:
                        return Err(
                            [
                                f"Subgraph reference node '{node_id}' can only connect to a map node, "
                                f"but '{edge_def.from_slot}' is wired to '{edge_def.to_node_id}' "
                                f"({self._nodes[edge_def.to_node_id].type})"
                            ]
                        )

        return None

    @abstractmethod
    def define_internal_mapping(
        self, _seen
    ) -> (
        None | Err
    ):  # this function runs at the beginning of each validate_runs and it find the internal mapping for the first time
        ...

    def prune_dead_edges(self) -> list[EdgeDef]:

        if not (
            self._all_input_schemas.keys() >= self._nodes.keys()
            and self._all_output_schemas.keys() >= self._nodes.keys()
        ):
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
        invalid_cycles = graph_meta.find_invalid_cycles(self._nodes_dict)

        for cycle in invalid_cycles:
            msg = (
                f"Invalid cycle — no loop node properly drives it "
                f"(needs 'continue'->cycle, 'loop'<-cycle, 'start'<-outside, 'break'->outside): "
                f"{' → '.join(cycle)} → {cycle[0]}"
            )
            errors.append(msg)

    @abstractmethod
    def _recursive_schema_population(self, _seen) -> Err | None: ...

    @abstractmethod
    def _input_satisfied(
        self,
        node_id: str,
        node_def: NodeDef,
        input_satisfied: dict[str, bool],
        output_satisfied: dict[str, bool],
        errors: list[str],
    ): ...

    @abstractmethod
    def endpoint_check(self, t: bool, s: bool, errors: list[str]): ...

    @abstractmethod
    def return_error(self, errors) -> Err | Ok: ...

    def validate_node_bindings(self, node_def: NodeDef, errors: list[str]):
        node_type = self.resolve_node(node_def.type)
        declared = node_type.binding_kinds  # required: must be present
        optional = (
            node_type.optional_binding_kinds
        )  # allowed to be absent; validated if present
        effective_bindings = self._bindings | node_def.bindings
        # Iterate required + optional. A missing required slot errors; a missing
        # optional slot is fine. When present, both are validated identically.
        for alias, kind in {**declared, **optional}.items():
            resource_ref = effective_bindings.get(alias, None)
            if resource_ref is None:
                if alias in optional:
                    self._warnings.append(
                        f"node '{node_def.id}': optional binding for slot '{alias}' "
                        f"(kind '{kind}') is not filled — the node runs without it"
                    )
                    continue  # optional & absent → allowed, just flagged
                errors.append(
                    f"node '{node_def.id}' is missing required binding for slot '{alias}' (kind '{kind}')"
                )
            else:
                if resource_ref.kind != kind:
                    errors.append(
                        f"node '{node_def.id}' slot '{alias}' expects kind '{kind}', "
                        f"got '{resource_ref.kind}'"
                    )
                    continue

                # Warn when this node overrides a graph-default-backed binding (e.g.
                # 'store') with a DIFFERENT resource than the graph uses — its I/O will
                # hit a different object store than the rest of the graph (a file written
                # to the graph store upstream won't be found by a node bound elsewhere).
                # Checked before the platform-default skip below so it fires in both
                # directions (node→custom vs graph-default, and node→default vs graph-custom).
                if alias in GRAPH_DEFAULT_BINDINGS and alias in node_def.bindings:
                    graph_ref = self._bindings.get(alias, GRAPH_DEFAULT_BINDINGS[alias])
                    if node_def.bindings[alias] != graph_ref:
                        self._warnings.append(
                            f"node '{node_def.id}': overrides the graph '{alias}' binding "
                            f"('{graph_ref.id}' → '{node_def.bindings[alias].id}') — it will use "
                            f"a different object store than the rest of the graph"
                        )

                if resource_ref in GRAPH_DEFAULT_BINDINGS.values():
                    continue
                try:
                    if not self._check_binding(
                        resource_ref
                    ):  # check that the ref is actually owned by the user
                        errors.append(
                            f"No resource saved of kind {resource_ref.kind} and alias {alias}"
                        )
                except KeyError as e:
                    errors.append(str(e))

    def validate_recursive_node_bindings(self, node_def: NodeDef, _seen):
        sub_builder, _ = self.build_subgraph(node_def, _seen)
        self._warnings.extend(sub_builder._warnings)

        # We've descended into this subgraph; its id joins the ancestor path so the
        # cycle guard in build_subgraph keeps firing as the binding walk goes deeper.
        inner_seen = _seen + (node_def.config["subgraph_id"],)

        for nested_def in sub_builder._nodes.values():
            binding_error_list = []
            sub_builder.validate_node_bindings(nested_def, binding_error_list)
            node_cls = sub_builder.resolve_node(nested_def.type)
            if issubclass(node_cls, (BaseSubgraphNode, SubgraphReferenceNode)):
                if (
                    nested_def.config["subgraph_id"]
                    not in sub_builder._all_subgraph_defs
                ):
                    # Invariant: every descendant of a cached subgraph is itself cached
                    # (define_internal_mapping validates depth-first before caching a parent).
                    # Reaching here means that invariant broke — fail loud, don't return silently.
                    return Err(
                        [
                            f"builder invariant violation: nested subgraph "
                            f"'{nested_def.config['subgraph_id']}' (node '{nested_def.id}') was reached "
                            f"during binding validation but is not in _all_subgraph_defs — its parent "
                            f"was cached before this descendant was validated"
                        ]
                    )
                errs = sub_builder.validate_recursive_node_bindings(
                    nested_def, inner_seen
                )
                match errs:
                    case Err(errors):
                        return Err(errors)
            if binding_error_list:
                return Err(binding_error_list)

        return None

    def resolve_node(self, type_name: str) -> type[BaseNode]:
        # Exact match, else the "base_subgraph.{id}" convention resolves to its base
        # class (mirrors registry.resolve). Looks up the frozen per-build catalog.
        if type_name in self._nodes_dict:
            return self._nodes_dict[type_name]
        base = type_name.split(".", 1)[0]
        if base in self._nodes_dict:
            return self._nodes_dict[base]
        raise KeyError(type_name)

    def _used_nodes(self) -> dict[str, type[BaseNode]]:
        """The slice of the frozen node catalog this graph references — its own
        nodes plus every (transitively nested) subgraph's — keyed as in the
        catalog, so subgraph node types collapse to their 'base_subgraph' base.
        Every type is known to resolve here: validate_with_errors checked first."""
        used: dict[str, type[BaseNode]] = {}
        node_defs = [*self._nodes.values()]
        for sub in self._all_subgraph_defs.values():
            node_defs.extend(sub.nodes.values())
        for node_def in node_defs:
            key = (
                node_def.type
                if node_def.type in self._nodes_dict
                else node_def.type.split(".", 1)[0]
            )
            used[key] = self._nodes_dict[key]
        return used

    def _handle_subgraph_ref_node(
        self, node_id, node_def, _seen, node_type
    ) -> "Err | None":
        self._all_input_schemas[node_id] = node_type.contract.input_ports
        self._all_output_schemas[node_id] = node_type.contract.output_slots
        sub_builder, subgraph_def_bindings = self.build_subgraph(node_def, _seen)
        result = sub_builder.validate_with_errors(
            _seen + (node_def.config["subgraph_id"],)
        )
        self._warnings.extend(sub_builder._warnings)
        match result:
            case OkSubgraph(schema, mapping):
                subgraph_def = SubgraphDef(
                    nodes=sub_builder._nodes,
                    edges=sub_builder._edges,
                    resources=subgraph_def_bindings,
                    mapping=mapping,
                    sub_schema=schema,
                )
                self._all_subgraph_defs[node_def.config["subgraph_id"]] = subgraph_def

                if len(schema.external_output_slots) != 1:
                    return Err(
                        [
                            f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                            f"a map processor must expose exactly one output slot, found {len(schema.external_output_slots)}"
                        ]
                    )
                if len(schema.external_input_ports) != 1:
                    return Err(
                        [
                            f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                            f"a map processor must expose exactly one input port, found {len(schema.external_input_ports)}"
                        ]
                    )

                output_schema = next(iter(schema.external_output_slots.values()))
                input_schema = next(iter(schema.external_input_ports.values()))
                path: list[str] = []
                if not self._types_match(output_schema, input_schema, path):
                    trace = " → ".join(reversed(path))
                    detail = f" (at {trace})" if trace else ""
                    return Err(
                        [
                            f"Subgraph reference node '{node_id}' (subgraph '{node_def.config['subgraph_id']}'): "
                            f"a map processor must map a type to itself, but input is {input_schema.__name__} "
                            f"and output is {output_schema.__name__}{detail}"
                        ]
                    )

                self._map_type_dict[node_def.id] = (
                    output_schema  # the single (and only) external boundary type, A in Collection[A]
                )

                return None
            case Err(err):
                return Err(
                    [
                        f"Subgraph reference node '{node_id}', pointing to subgraph '{node_def.config['subgraph_id']}': {m}"
                        for m in err
                    ]
                )

    def validate_with_errors(self, _seen: tuple[str, ...] = ()) -> "Err | Ok":
        """
        Full scan — collects every problem. The concrete builder's return_error()
        shapes the result: GraphBuilder returns a plain list[str] (empty == valid),
        SubgraphBuilder returns OkSubgraph (carrying schema + mapping) / Err.

        _recursive_schema_population may raise SubgraphNotFoundError / SubgraphCycleError
        when a nested subgraph is missing or forms a cycle. Those are hard errors, not
        validation findings — let them propagate; do NOT continue validating.
        """

        errors = []
        for node_id, node_def in self._nodes.items():
            try:
                self.resolve_node(node_def.type)
            except KeyError:
                errors.append(f"node '{node_id}' has unknown type '{node_def.type}'")

        if errors:
            return Err(errors=errors)

        for edge_def in self._edges:
            self._to_node_edges.setdefault(edge_def.to_node_id, []).append(edge_def)
            self._from_node_edges.setdefault(edge_def.from_node_id, []).append(edge_def)

        match self._recursive_schema_population(_seen):
            case Err(err):
                return Err(err)

        errors = []
        t = False
        s = False

        self._flag_invalid_cycles(errors=errors)

        for node_id, node_def in self._nodes.items():
            self.validate_node_bindings(node_def, errors)

            node_class = self.resolve_node(node_def.type)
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
                        msg = (
                            f"Node '{node_id}' ({node_def.type}): config invalid — "
                            f"{[err['msg'] for err in e.errors()]}"
                        )
                        errors.append(msg)

            input_satisfied: dict[str, bool] = {
                port: False for port in input_port_contracts
            }
            output_satisfied: dict[str, bool] = {
                slot: False for slot in output_slot_contracts
            }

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

            if node_id in self._to_node_edges:
                edge_def_list = self._to_node_edges[node_id]
                for edge_def in edge_def_list:
                    port = edge_def.to_port
                    if port not in input_port_contracts:
                        msg = (
                            f"Edge → '{node_id}': port '{port}' does not exist on "
                            f"'{node_def.type}' (valid: {list(input_port_contracts)})"
                        )
                        errors.append(msg)
                        continue

                    input_satisfied[port] = True

                    from_node = self._nodes[edge_def.from_node_id]
                    # use the pre-resolved schema maps (handles subgraph nodes, which have no .contract)
                    from_slot_contracts = self._all_output_schemas[
                        edge_def.from_node_id
                    ]
                    if edge_def.from_slot not in from_slot_contracts:
                        continue  # invalid slot reported when processing from_node's outbound edges
                    output_contract = from_slot_contracts[edge_def.from_slot]
                    path: list[str] = []

                    if not self._types_match(
                        output_contract, input_port_contracts[port], path
                    ):
                        trace = " → ".join(reversed(path))
                        detail = f" (at {trace})" if trace else ""
                        msg = (
                            f"Edge '{edge_def.from_node_id}'→'{node_id}' "
                            f"(slot '{edge_def.from_slot}' → port '{port}'): "
                            f"schema mismatch — {from_node.type} outputs "
                            f"{output_contract.__name__} but {node_def.type} "
                            f"expects {input_port_contracts[port].__name__}{detail}"
                        )
                        errors.append(msg)
                    from_class = self.resolve_node(from_node.type)
                    emitted = getattr(from_class, "emitted_formats", None)
                    supported = getattr(node_class, "supported_formats", None)
                    if emitted is not None and supported is not None:
                        stray = [e for e in emitted if e not in supported]
                        if stray:
                            self._warnings.append(
                                f"Edge '{edge_def.from_node_id}'→'{node_id}': {from_node.type} may emit "
                                f"{stray} which {node_def.type} does not accept (accepts {supported})"
                            )

            if node_id in self._from_node_edges:
                edge_def_list = self._from_node_edges[node_id]
                for edge_def in edge_def_list:
                    slot = edge_def.from_slot
                    if slot not in output_slot_contracts:
                        msg = (
                            f"Edge '{node_id}' →: slot '{slot}' does not exist on "
                            f"'{node_def.type}' (valid: {list(output_slot_contracts)})"
                        )
                        errors.append(msg)
                        continue
                    output_satisfied[slot] = True

            self._input_satisfied(
                node_id=node_id,
                node_def=node_def,
                input_satisfied=input_satisfied,
                output_satisfied=output_satisfied,
                errors=errors,
            )

        self.endpoint_check(t=t, s=s, errors=errors)

        return self.return_error(errors)

    @abstractmethod
    def validate(self) -> bool: ...
