"""Shared request schema + node-type guard for the /graphs and /subgraphs routers."""
from fastapi import HTTPException
from pydantic import BaseModel

from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.nodes.catalog.registry import resolve
from app.workflow_engine.core.binding import ResourceRef

class GraphPayload(BaseModel):
    name: str
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]
    # alias -> ResourceRef, matching GraphDef.resources. Keyed by alias so the dict
    # itself enforces alias-uniqueness (a duplicate alias overwrites). Defaults to
    # empty so a graph with no injected resources need not send the field.
    resources: dict[str, ResourceRef] = {}


def validate_node_types(nodes: dict[str, NodeDef]):
    """422 if any node references a type that isn't in the registry."""
    for node_def in nodes.values():
        try:
            resolve(node_def.type)
        except KeyError:
            raise HTTPException(status_code=422, detail=f"Unknown node type: '{node_def.type}'")
