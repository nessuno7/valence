"""Manifest of the platform's graph-level default bindings.

Single source of truth is `GRAPH_DEFAULT_BINDINGS` (core.binding) — the aliases the
platform injects into every graph's resource pool (object store, LLM, …). The
frontend fetches this to render a graph-level picker per default (defaulting to the
platform binding, overridable with a saved binding of the same kind). Adding a kind
to GRAPH_DEFAULT_BINDINGS makes it appear in the UI automatically — no frontend edit.
"""
from fastapi import APIRouter
from pydantic import BaseModel

from app.workflow_engine.core.binding import GRAPH_DEFAULT_BINDINGS


class GraphDefaultBinding(BaseModel):
    alias: str      # the graph-pool alias a node reads (e.g. "store", "llm")
    kind: str       # binding kind → drives which saved bindings are selectable


router = APIRouter(prefix="/graph-defaults", tags=["graph-defaults"])


@router.get("", response_model=list[GraphDefaultBinding])
def list_graph_defaults():
    return [
        GraphDefaultBinding(alias=alias, kind=ref.kind)
        for alias, ref in GRAPH_DEFAULT_BINDINGS.items()
    ]
