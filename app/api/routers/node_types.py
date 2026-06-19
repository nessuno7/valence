# Exposes the node palette (types, ports, config fields) to the frontend so it
# no longer hardcodes a mirror of the backend registry.
from fastapi import APIRouter

import app.workflow_engine.nodes  # noqa: F401 — import triggers @register_node decorators
from app.workflow_engine.nodes.catalog import build_static_catalog, build_dynamic_catalog
from app.api.deps import MOCK_USER_ID

router = APIRouter(prefix="/node-types", tags=["node-types"])


@router.get("/")
def get_node_types():
    static_list = build_static_catalog()
    dynamic_list = build_dynamic_catalog(MOCK_USER_ID)
    return {
            "categories": static_list["categories"] + dynamic_list["categories"],
            "nodes": static_list["nodes"] + dynamic_list["nodes"]
            }
