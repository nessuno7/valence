"""Aggregator for resource (credential) CRUD routers.

One router per resource kind (db_connections, cloud_services, …), each owning its
own table and payload — mirrors the per-kind decentralization in
`workflow_engine/bindings/registry.py`. They're collected under a single
`/resources` prefix here so `main.py` includes ONE router and adding a new kind
never edits `main.py` — just add a module and include it below.
"""
from fastapi import APIRouter

from . import db_connections, cloud_services, langfuse_projects, graph_defaults, http_auth

router = APIRouter(prefix="/resources")
router.include_router(db_connections.router)
router.include_router(cloud_services.router)
router.include_router(langfuse_projects.router)
router.include_router(graph_defaults.router)
router.include_router(http_auth.router)
