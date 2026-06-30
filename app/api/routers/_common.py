"""Shared request schema + node-type guard for the /graphs and /subgraphs routers."""
from fastapi import HTTPException
from pydantic import BaseModel

from app.workflow_engine.core.node import NodeDef
from app.workflow_engine.core.edge import EdgeDef
from app.workflow_engine.nodes.catalog.registry import resolve


class GraphPayload(BaseModel):
    name: str
    nodes: dict[str, NodeDef]
    edges: list[EdgeDef]


def validate_node_types(nodes: dict[str, NodeDef]):
    """422 if any node references a type that isn't in the registry."""
    for node_def in nodes.values():
        try:
            resolve(node_def.type)
        except KeyError:
            raise HTTPException(status_code=422, detail=f"Unknown node type: '{node_def.type}'")
