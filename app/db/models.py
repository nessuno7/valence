# GraphDefinition, GraphLayout ORM models

from sqlalchemy import Column, String, JSON, DateTime, func
from sqlalchemy.orm import DeclarativeBase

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