# Exposes the node palette (types, ports, config fields) to the frontend so it
# no longer hardcodes a mirror of the backend registry.
from fastapi import APIRouter

import app.workflow_engine.nodes  # noqa: F401 — import triggers @register_node decorators
from app.workflow_engine.nodes.catalog import build_catalog

router = APIRouter(prefix="/node-types", tags=["node-types"])


@router.get("/")
def get_node_types():
    return build_catalog()
