# GraphDefinition, GraphLayout ORM models

from sqlalchemy import Column, String, JSON, DateTime, Integer, func, UniqueConstraint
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
    resources   = Column(JSON, nullable=False, default=dict) # injected resources for the whole graph; {} when none
    created_at  = Column(DateTime, server_default=func.now())
    updated_at  = Column(DateTime, server_default=func.now(), onupdate=func.now())


class SubgraphDefinition(Base):
    __tablename__ = "subgraph_definitions"

    id          = Column(String, primary_key=True)
    user_id     = Column(String, nullable=False, index=True)
    name        = Column(String, nullable=False)
    nodes       = Column(JSON, nullable=False)  # serialized dict of NodeDef
    edges       = Column(JSON, nullable=False)  # serialized list of EdgeDef
    resources   = Column(JSON, nullable=False, default=dict) # injected resources for the whole graph; {} when none
    created_at  = Column(DateTime, server_default=func.now())
    updated_at  = Column(DateTime, server_default=func.now(), onupdate=func.now())
    mapping     = Column(JSON, nullable=True) # when null it means that it validated with errors
    frontend_fields = Column(JSON, nullable=True)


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
class CloudFile(Base):
    __tablename__ = "cloud_files"

    id = Column(String, primary_key=True) # file id made using uuid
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

# 
class DatabaseConnection(Base):
    """A user-registered database the workflow engine can bind to a node.
    Only `id` ever travels through a GraphDef / workflow arg (as ResourceRef.id);
    the password never leaves this table unencrypted."""
    __tablename__ = "database_connections"
    __table_args__ = (
        # names populate the injection dropdown — keep them unique per user
        UniqueConstraint("user_id", "name", name="uq_dbconn_user_name"),
    )

    id       = Column(String, primary_key=True)          # uuid; the ResourceRef target
    user_id  = Column(String, nullable=False, index=True)
    name     = Column(String, nullable=False)            # human label ("Sales Prod")

    # ── non-secret connection metadata (safe to show read-only in the UI) ──
    dialect_driver = Column(String, nullable=False)      # "postgresql+asyncpg", "mysql+pymysql", ...
    host     = Column(String, nullable=False)
    port     = Column(Integer, nullable=True)            # None -> driver default
    database = Column(String, nullable=False)
    username = Column(String, nullable=False)

    # ── secret ──
    # Ciphertext only. Encrypt/decrypt in the repo/service layer with a key from
    # settings (e.g. Fernet); the model just stores opaque bytes-as-text.
    password_encrypted = Column(String, nullable=False)

    # SSL/connect args, schema, timeouts, etc. Encrypt at the service layer if it
    # ever carries cert/key material.
    options  = Column(JSON, nullable=True)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())


class CloudService(Base):
    """A user's S3-compatible object-store credential. Ciphertext-only for the
    secret key — the plaintext never leaves this table (encrypt/decrypt in the
    repo layer, key from core.security). Row id is the ResourceRef target for a
    kind="s3" binding."""
    __tablename__ = "cloud_service"

    id       = Column(String, primary_key=True)          # uuid; the ResourceRef target
    user_id  = Column(String, nullable=False, index=True)
    name     = Column(String, nullable=False)            # human label ("My AWS")

    # ── non-secret metadata (safe to show read-only in the UI) ──
    aws_access_key_id = Column(String, nullable=False)   # public identifier, like a username
    bucket            = Column(String, nullable=False)   # target bucket — S3 analog of DatabaseConnection.database
    endpoint_url      = Column(String, nullable=True)    # None → real AWS; set for MinIO/S3-compatible
    region_name       = Column(String, nullable=True)    # None → boto3 default
    public_endpoint_url = Column(String, nullable=True)    # browser-facing presign endpoint; None → falls back to endpoint_url
    
    # ── secret ──
    # Ciphertext only. Encrypt on write, decrypt only in the runtime resolver.
    aws_secret_access_key_encrypted = Column(String, nullable=False)

    created_at = Column(DateTime, server_default=func.now())
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

class LangfuseProject(Base):
    __tablename__ = "langfuse_project"

    id       = Column(String, primary_key=True)         
    user_id  = Column(String, nullable=False, index=True)
    name     = Column(String, nullable=False)

    public_key  = Column(String, nullable=False)   
    host        = Column(String, nullable=True)  
    secret_key_encrypted    = Column(String, nullable=False)  # encrypted

    open_router_key_encrypted         = Column(String, nullable=False)


class SchemaDefinition(Base):
    __tablename__ = "schema_definition"

    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    name       = Column(String, nullable=False)
    fields     = Column(JSON, nullable=False)
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_schema_user_name"),)


class ContractDefinition(Base):
    __tablename__ = "contract_definition"

    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    name       = Column(String, nullable=False)
    input_ports     = Column(JSON, nullable=False)
    output_slots    = Column(JSON, nullable=False) 
    config_schema   = Column(String, nullable=True)    # single BaseModel name, or None when the contract takes no config
    updated_at      = Column(DateTime, server_default=func.now(), onupdate=func.now())
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_contract_user_name"),)

class NodeUserDefinition(Base):
    __tablename__ = "node_definition"


    id         = Column(String, primary_key=True)
    user_id    = Column(String, nullable=False, index=True)
    name       = Column(String, nullable=False)
    type       = Column(String, nullable=False) # selecetd from the base node classes (will need anotehr registry for that)
    contract   = Column(String, nullable=False) # contract name from contract db table
    label      = Column(String, nullable=True) 
    description = Column(String, nullable=True) # if user doesn't want to describe then don't
    config_labels = Column(JSON, nullable=True) # nullable when there is no config field
    bindings_kinds = Column(JSON, nullable=True) # when no bindigns needed
    code_submission = Column(String, nullable=True) # user snippet; null for LLM nodes (requires_code=False)
    updated_at      = Column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_node_user_name"),)

    """
    category: str = "other"            # inherited by type
    color: str | None = None           # inherited
    validate_config_at_build: inherted by type
    """ 
    # all crud will check that ype is in the register_type registry that contains al BaseTypes



