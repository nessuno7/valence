# GraphDefinition, GraphLayout ORM models

from datetime import datetime

from pydantic import TypeAdapter
from sqlalchemy import String, JSON, DateTime, Integer, Boolean, func, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from ..core.config import settings
from app.workflow_engine.dev.http_schemas import AuthConfig


class Base(DeclarativeBase):
    pass


_auth_adapter = TypeAdapter(AuthConfig)

class AuthConfigType(TypeDecorator):
    # Column type for AuthConfig. Lives here, not in http_schemas: the engine imports
    # that module transitively inside the Temporal workflow sandbox, which must stay
    # free of sqlalchemy (see bindings/http_auth.py for the rationale).
    impl = JSON            # generic default; JSONB on postgres via load_dialect_impl
    cache_ok = True

    def load_dialect_impl(self, dialect):
        # JSONB on postgres (indexable, the prod DB); plain JSON everywhere else so the
        # SQLite test engine can compile the column too.
        impl = JSONB() if dialect.name == "postgresql" else JSON()
        return dialect.type_descriptor(impl)

    def process_bind_param(self, value, dialect):    # Python → DB
        return None if value is None else _auth_adapter.dump_python(value, mode="json")

    def process_result_value(self, value, dialect):  # DB → Python
        return None if value is None else _auth_adapter.validate_python(value)

class GraphDefinition(Base):
    __tablename__ = "graph_definitions"

    id: Mapped[str]          = mapped_column(String, primary_key=True)
    user_id: Mapped[str]     = mapped_column(String, index=True)
    name: Mapped[str]        = mapped_column(String)
    nodes: Mapped[dict]      = mapped_column(JSON)  # serialized dict of NodeDef
    edges: Mapped[list]      = mapped_column(JSON)  # serialized list of EdgeDef
    resources: Mapped[dict]  = mapped_column(JSON, default=dict)  # injected resources for the whole graph; {} when none
    webhook_secret: Mapped[str | None] = mapped_column(String, nullable=True, default=None)  # encrypted per-graph HMAC key; verifies webhook-triggered runs (external_inputs). Never plaintext.
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class SubgraphDefinition(Base):
    __tablename__ = "subgraph_definitions"

    id: Mapped[str]          = mapped_column(String, primary_key=True)
    user_id: Mapped[str]     = mapped_column(String, index=True)
    name: Mapped[str]        = mapped_column(String)
    nodes: Mapped[dict]      = mapped_column(JSON)  # serialized dict of NodeDef
    edges: Mapped[list]      = mapped_column(JSON)  # serialized list of EdgeDef
    resources: Mapped[dict]  = mapped_column(JSON, default=dict)  # injected resources for the whole graph; {} when none
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    mapping: Mapped[dict | None] = mapped_column(JSON)  # when null it means that it validated with errors
    frontend_fields: Mapped[dict | None] = mapped_column(JSON)


class WorkflowRun(Base):
    __tablename__ = "workflow_runs"

    workflow_id: Mapped[str] = mapped_column(String, primary_key=True)  # Temporal workflow id
    user_id: Mapped[str]     = mapped_column(String, index=True)
    graph_id: Mapped[str]    = mapped_column(String, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # Terminal outcome, cached from Temporal the first time the router observes
    # a closed workflow. NULL while the run is still live. Once set, status
    # reads serve from here and never touch Temporal again.
    status: Mapped[str | None]        = mapped_column(String)   # completed/failed/cancelled/terminated/timed_out
    failed_node: Mapped[str | None]   = mapped_column(String)   # node id, for "failed" runs
    error_message: Mapped[str | None] = mapped_column(String)   # human-readable failure/terminal message
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    result: Mapped[dict | None]       = mapped_column(JSON)  # workflow return value, keyed by sink node id, with string output message

class ChildRun(Base):
    __tablename__ = "child_runs"

    child_workflow_id: Mapped[str] = mapped_column(String, primary_key=True)  # sub-<uuid> / map-<nodeid>-<i>-<uuid>
    user_id: Mapped[str]           = mapped_column(String, index=True)
    subgraph_id: Mapped[str]       = mapped_column(String, index=True)  # design-time SubgraphDefinition.id — what the library browses by
    root_workflow_id: Mapped[str]  = mapped_column(String, index=True)  # top-level WorkflowRun.workflow_id this descends from
    parent_workflow_id: Mapped[str] = mapped_column(String, index=True)  # immediate parent (== root for depth-1 children)
    node_id: Mapped[str]           = mapped_column(String)  # the subgraphRef/map node in the parent that spawned it
    item_index: Mapped[int | None] = mapped_column(Integer)  # map fan-out index; NULL for a plain subgraphRef child
    # run_id lands one event after the id (STARTED, not INITIATED); NULL until then.
    run_id: Mapped[str | None]     = mapped_column(String)
    # Terminal outcome, cached the first time the child is observed closed. NULL while live.
    status: Mapped[str | None]        = mapped_column(String)   # completed/failed/cancelled/terminated/timed_out
    error_message: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[datetime]   = mapped_column(DateTime, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


# This sotres metadata regardin the files stored in the cloud (not the actual bytes)
# id (uuid pk), user_id, graph_id?, workflow_id?, node_id?,
# bucket, key, filename, content_type, size_bytes, etag, created_at
class CloudFile(Base):
    __tablename__ = "cloud_files"

    id: Mapped[str] = mapped_column(String, primary_key=True)  # file id made using uuid
    user_id: Mapped[str]     = mapped_column(String, index=True)
    graph_id: Mapped[str]    = mapped_column(String, index=True)
    node_id: Mapped[str]     = mapped_column(String, index=True)
    status: Mapped[str]      = mapped_column(String, default="pending")
    bucket: Mapped[str]      = mapped_column(String, default=settings.s3_bucket)
    key: Mapped[str]         = mapped_column(String)  # The object's full path/identifier within the bucket
    filename: Mapped[str]    = mapped_column(String)
    content_type: Mapped[str] = mapped_column(String)
    size_bytes: Mapped[int]  = mapped_column(Integer)
    etag: Mapped[str | None] = mapped_column(String)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime)
    batch_id: Mapped[str | None] = mapped_column(String, index=True)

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

    id: Mapped[str]      = mapped_column(String, primary_key=True)  # uuid; the ResourceRef target
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)                    # human label ("Sales Prod")

    # ── non-secret connection metadata (safe to show read-only in the UI) ──
    dialect_driver: Mapped[str] = mapped_column(String)            # "postgresql+asyncpg", "mysql+pymysql", ...
    host: Mapped[str]     = mapped_column(String)
    port: Mapped[int | None] = mapped_column(Integer)              # None -> driver default
    database: Mapped[str] = mapped_column(String)
    username: Mapped[str] = mapped_column(String)

    # ── secret ──
    # Ciphertext only. Encrypt/decrypt in the repo/service layer with a key from
    # settings (e.g. Fernet); the model just stores opaque bytes-as-text.
    password_encrypted: Mapped[str] = mapped_column(String)

    # SSL/connect args, schema, timeouts, etc. Encrypt at the service layer if it
    # ever carries cert/key material.
    options: Mapped[dict | None] = mapped_column(JSON)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class CloudService(Base):
    """A user's S3-compatible object-store credential. Ciphertext-only for the
    secret key — the plaintext never leaves this table (encrypt/decrypt in the
    repo layer, key from core.security). Row id is the ResourceRef target for a
    kind="s3" binding."""
    __tablename__ = "cloud_service"

    id: Mapped[str]      = mapped_column(String, primary_key=True)  # uuid; the ResourceRef target
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)                    # human label ("My AWS")

    # ── non-secret metadata (safe to show read-only in the UI) ──
    aws_access_key_id: Mapped[str] = mapped_column(String)         # public identifier, like a username
    bucket: Mapped[str]            = mapped_column(String)         # target bucket — S3 analog of DatabaseConnection.database
    endpoint_url: Mapped[str | None] = mapped_column(String)       # None → real AWS; set for MinIO/S3-compatible
    region_name: Mapped[str | None]  = mapped_column(String)       # None → boto3 default
    public_endpoint_url: Mapped[str | None] = mapped_column(String)  # browser-facing presign endpoint; None → falls back to endpoint_url

    # ── secret ──
    # Ciphertext only. Encrypt on write, decrypt only in the runtime resolver.
    aws_secret_access_key_encrypted: Mapped[str] = mapped_column(String)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

class LangfuseProject(Base):
    __tablename__ = "langfuse_project"

    id: Mapped[str]      = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String) # alias

    public_key: Mapped[str] = mapped_column(String)
    host: Mapped[str | None] = mapped_column(String)
    secret_key_encrypted: Mapped[str] = mapped_column(String)  # encrypted

    open_router_key_encrypted: Mapped[str] = mapped_column(String)

class HttpRequestAuth(Base):
    """A user's HTTP auth credential — the ResourceRef target for a kind="http_auth"
    binding. `configs` is the discriminated AuthConfig blob; its type-specific secret
    field is ciphertext at rest (encrypted in the repo layer, decrypted only in the
    runtime resolver). Mirrors the other credential tables."""
    __tablename__ = "http_request_auth"
    __table_args__ = (
        # names populate the injection dropdown — keep them unique per user
        UniqueConstraint("user_id", "name", name="uq_http_auth_user_name"),
    )

    id: Mapped[str]      = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)          # human label / injection alias
    type: Mapped[str] = mapped_column(String)             # set from config.type; can't drift
    configs: Mapped[AuthConfig] = mapped_column(AuthConfigType)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())




class SchemaDefinition(Base):
    __tablename__ = "schema_definition"

    id: Mapped[str]      = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)
    fields: Mapped[dict] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_schema_user_name"),)


class ContractDefinition(Base):
    __tablename__ = "contract_definition"

    id: Mapped[str]      = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)
    input_ports: Mapped[dict]  = mapped_column(JSON)
    output_slots: Mapped[dict] = mapped_column(JSON)
    config_schema: Mapped[str | None] = mapped_column(String)    # single BaseModel name, or None when the contract takes no config
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_contract_user_name"),)

class NodeUserDefinition(Base):
    __tablename__ = "node_definition"


    id: Mapped[str]      = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    name: Mapped[str]    = mapped_column(String)
    type: Mapped[str]    = mapped_column(String)  # selecetd from the base node classes (will need anotehr registry for that)
    contract: Mapped[str] = mapped_column(String)  # contract name from contract db table
    label: Mapped[str | None] = mapped_column(String)
    description: Mapped[str | None] = mapped_column(String)  # if user doesn't want to describe then don't
    config_labels: Mapped[dict | None] = mapped_column(JSON)  # nullable when there is no config field
    binding_kinds: Mapped[dict | None] = mapped_column(JSON)  # when no bindings needed
    code_submission: Mapped[str | None] = mapped_column(String)  # user snippet; null for LLM nodes (requires_code=False)
    dev: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")  # run code on the worker WITHOUT the docker sandbox
    supported_formats: Mapped[list | None] = mapped_column(JSON)  # file exts accepted on file-typed inputs; null = base type's claim
    emitted_formats: Mapped[list | None] = mapped_column(JSON)    # file exts emitted on file-typed outputs; null = base type's claim
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_node_user_name"),)

    """
    category: str = "other"            # inherited by type
    color: str | None = None           # inherited
    validate_config_at_build: inherted by type
    """
    # all crud will check that ype is in the register_type registry that contains al BaseTypes
