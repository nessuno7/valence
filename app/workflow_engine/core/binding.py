from pydantic import BaseModel

class ResourceRef(BaseModel):
    kind: str
    alias: str # must be a unique name, if not uniqu it gets overidden, alias = database.name given by user
    id: str


# The platform's self-hosted object store, injected into every graph's resource
# pool as the fallback "store" binding. Its id is a reserved sentinel (never a
# uuid), so the s3 resolver builds it from .env settings instead of a DB row.
DEFAULT_S3_ID = "default"
DEFAULT_S3_REF = ResourceRef(kind="s3", alias="store", id=DEFAULT_S3_ID)


DEFAULT_LANGFUSE_ID = "default"
DEFAULT_LANGFUSE_REF = ResourceRef(kind="llm", alias="llm", id=DEFAULT_LANGFUSE_ID)

# The graph-level bindings the platform injects into every graph's resource pool as a
# fallback (a user's own binding for the same alias overrides it). This ONE set drives
# both jobs: default seeding (default_binding_pool below) and the parent↔subgraph
# conflict warning in the builder — only these aliases are conflict-checked, since only
# they carry a platform default a subgraph could silently diverge from. Add a kind here
# and both behaviours pick it up.
GRAPH_DEFAULT_BINDINGS: dict[str, ResourceRef] = {DEFAULT_S3_REF.alias: DEFAULT_S3_REF, DEFAULT_LANGFUSE_REF.alias: DEFAULT_LANGFUSE_REF}


def default_binding_pool(resources: dict[str, ResourceRef]) -> dict[str, ResourceRef]:
    """Platform defaults, overridden by the graph's own resources. Single source of
    truth for 'default + overrides', shared by the API builders and the runtime
    executor so build-time and run-time agree."""
    return GRAPH_DEFAULT_BINDINGS | resources