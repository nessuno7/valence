# Exposes the schema catalog (developer + user schemas, with fields) to the
# frontend so it can offer type choices when building schemas/nodes. Mirrors
# node_types.py.
from fastapi import APIRouter, Request, Response, Depends
from sqlalchemy.orm import Session
from app.db.session import get_db

import app.workflow_engine.dev.nodes  # noqa: F401 — import triggers @register_schema decorators
from app.workflow_engine.schemas.catalog import (
    build_static_schema_catalog,
    build_dynamic_schema_catalog,
    schema_catalog_etag,
)
from app.api.deps import MOCK_USER_ID

router = APIRouter(prefix="/schema-types", tags=["schema-types"])


@router.get("/")
def get_schema_types(request: Request, response: Response, db: Session = Depends(get_db)):
    # Conditional GET: the ETag is a cheap fingerprint (static-code hash + the
    # user's schema count/last-modified). When it matches If-None-Match we return
    # 304 and skip rebuilding the dynamic catalog.
    etag = schema_catalog_etag(db, MOCK_USER_ID)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-cache"  # cache, but always revalidate
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=response.headers)

    static_list = build_static_schema_catalog()
    dynamic_list = build_dynamic_schema_catalog(db, MOCK_USER_ID)
    return {
        "categories": static_list["categories"] + dynamic_list["categories"],
        "schemas": static_list["schemas"] + dynamic_list["schemas"],
        "scalars": static_list["scalars"],
        "containers": static_list["containers"],
    }
