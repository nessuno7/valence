"""Shared request schema + node-type guard for the /graphs and /subgraphs routers."""
from fastapi import HTTPException
from pydantic import BaseModel, field_validator

from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.nodes.materialize import resolve_user_node, UnknownNodeTypeError
from app.workflow_engine.core.binding import ResourceRef


class GraphPayload(BaseModel):
    name: str
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]
    # alias -> ResourceRef, matching GraphDef.resources. Keyed by alias so the dict
    # itself enforces alias-uniqueness (a duplicate alias overwrites). Defaults to
    # empty so a graph with no injected resources need not send the field.
    resources: dict[str, ResourceRef] = {}

    @field_validator("nodes")
    @classmethod
    def _node_ids_dot_free(cls, nodes: dict[str, NodeDef]) -> dict[str, NodeDef]:
        # node_def.id becomes the extended id `{workflow_id}.{node_id}` for subgraph
        # input routing; a dot in the id breaks the rsplit('.', 1) recovery. Guard here
        # since NodeDef.id is client-supplied and otherwise never dot-checked.
        for node in nodes.values():
            reject_dot(node.id, "node id")
        return nodes


def reject_dot(value: str, label: str) -> str:
    """Reject '.' in an atomic identifier. '.' is a reserved delimiter (subgraph
    boundary keys `{node_id}.{port}`, node-type `base_subgraph.{id}` resolution), so
    schema/contract/node names and schema field names must stay dot-free. Raised in a
    Pydantic field_validator → FastAPI returns 422."""
    if "." in value:
        raise ValueError(f"{label} '{value}' must not contain '.' (reserved delimiter)")
    return value


def validate_node_types(nodes: dict[str, NodeDef], user_nodes_dict: dict):
    """422 if any node references a type that isn't in the registry."""
    for node_def in nodes.values():
        try:
            resolve_user_node(node_def.type, user_nodes_dict)
        except UnknownNodeTypeError:
            raise HTTPException(status_code=422, detail=f"Unknown node type: '{node_def.type}'")