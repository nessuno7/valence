# GraphDefinition, GraphLayout ORM models

from sqlalchemy import Column, String, JSON, DateTime, Integer, func
from sqlalchemy.orm import DeclarativeBase
from ..core.config import settings

class Base(DeclarativeBase):
    pass

class GraphDefinition(Base):
    __tablename__ = "graph_definitions"

    id          = Column(String, primary_key=True)
    user_id     = Column(String, nullable=False, index=True)
    name        = Column(String, nullable=False)
    nodes       = Column(JSON, nullable=False)  # serialized dict of NodeDef
    edges       = Column(JSON, nullable=False)  # serialized list of EdgeDef
    created_at  = Column(DateTime, server_default=func.now())
    updated_at  = Column(DateTime, server_default=func.now(), onupdate=func.now())

class SubgraphDefinition(Base):
    __tablename__ = "subgraph_definitions"

    id          = Column(String, primary_key=True)
    user_id     = Column(String, nullable=False, index=True)
    name        = Column(String, nullable=False)
    nodes       = Column(JSON, nullable=False)  # serialized dict of NodeDef
    edges       = Column(JSON, nullable=False)  # serialized list of EdgeDef
    created_at  = Column(DateTime, server_default=func.now())
    updated_at  = Column(DateTime, server_default=func.now(), onupdate=func.now())
    mapping     = Column(JSON, nullable=True) # when null it means that it validated with errors


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    workflow_id = Column(String, primary_key=True)  # Temporal workflow id
    user_id     = Column(String, nullable=False, index=True)
    graph_id    = Column(String, nullable=False, index=True)
    created_at  = Column(DateTime, server_default=func.now())
    # Terminal outcome, cached from Temporal the first time the router observes
    # a closed workflow. NULL while the run is still live. Once set, status
    # reads serve from here and never touch Temporal again.
    status        = Column(String, nullable=True)   # completed/failed/cancelled/terminated/timed_out
    failed_node   = Column(String, nullable=True)   # node id, for "failed" runs
    error_message = Column(String, nullable=True)   # human-readable failure/terminal message
    finished_at   = Column(DateTime, nullable=True)
    result        = Column(JSON, nullable=True) # workflow return value, keyed by sink node id, with string output message

# This sotres metadata regardin the files stored in the cloud (not the actual bytes)
# id (uuid pk), user_id, graph_id?, workflow_id?, node_id?,
# bucket, key, filename, content_type, size_bytes, etag, created_at
class CloudFiles(Base):
    __tablename__ = "cloud_files"

    id = Column(String, primary_key=True) # file id made using uuid
    # workflow_id = Column(String, nullable=False, index=True)  NO WORKFLOW ID, when files are uploaded they are used by the graph, not the singulr workflow
    user_id     = Column(String, nullable=False, index=True)
    graph_id    = Column(String, nullable=False, index=True)
    node_id     = Column(String, nullable=False, index=True)
    status      = Column(String, nullable=False, default="pending")
    bucket      = Column(String, nullable=False, default=settings.s3_bucket)
    key         = Column(String, nullable=False) # The object's full path/identifier within the bucket
    filename    = Column(String, nullable=False)
    content_type = Column(String, nullable=False)
    size_bytes  = Column(Integer, nullable=False)
    etag        = Column(String, nullable=True)
    uploaded_at  = Column(DateTime, nullable=True)
    batch_id = Column(String, index=True, nullable=True)


