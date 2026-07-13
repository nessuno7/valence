# Exposes the dev-contract catalog (built-in NodeContracts, with ports/config) to
# the frontend so it can offer contract choices when building nodes. Mirrors
# schema_types.py, but purely static — dev contracts have no per-user rows.
from fastapi import APIRouter, Request, Response

import app.workflow_engine.dev.nodes  # noqa: F401 — import triggers register_contract() calls
from app.workflow_engine.contracts.catalog import (
    build_static_contract_catalog,
    contract_catalog_etag,
)

router = APIRouter(prefix="/contract-types", tags=["contract-types"])


@router.get("/")
def get_contract_types(request: Request, response: Response):
    # Conditional GET: the ETag is a cheap fingerprint (static-code hash). When it
    # matches If-None-Match we return 304 and skip rebuilding the catalog.
    etag = contract_catalog_etag()
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "no-cache"  # cache, but always revalidate
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=response.headers)

    return build_static_contract_catalog()
