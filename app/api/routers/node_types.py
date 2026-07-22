# Exposes the node palette (types, ports, config fields) to the frontend so it
# no longer hardcodes a mirror of the backend registry.
from fastapi import APIRouter, Request, Response, Depends
from sqlalchemy.orm import Session
from app.db.session import get_db

import app.workflow_engine.dev.nodes  # noqa: F401 — import triggers @register_node decorators
from app.workflow_engine.nodes.catalog import (
    build_static_catalog,
    build_dynamic_catalog,
    catalog_etag,
)
from app.api.deps import MOCK_USER_ID

router = APIRouter(prefix="/node-types", tags=["node-types"])


@router.get("/")
def get_node_types(request: Request, response: Response, db: Session = Depends(get_db)):
    # Conditional GET: the ETag is a cheap fingerprint (static-code hash + the
    # user's subgraph count/last-modified). When it matches the client's
    # If-None-Match we return 304 and skip rebuilding the dynamic palette — the
    # palette is refetched on every canvas mount but changes rarely.
    etag = catalog_etag(db, MOCK_USER_ID)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-cache"  # cache, but always revalidate
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=response.headers)

    static_list = build_static_catalog()
    dynamic_list = build_dynamic_catalog(db, MOCK_USER_ID)
    return {
            "categories": list(dict.fromkeys(static_list["categories"] + dynamic_list["categories"])),
            "nodes": static_list["nodes"] + dynamic_list["nodes"]
            }
