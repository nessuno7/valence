// Mirrors app/workflow_engine/core/{node,edge,graph}.py and the /graphs, /runs router shapes.

// A resource binding filled into one of a node's declared slots. Mirrors
// app/workflow_engine/core/binding.py ResourceRef. `alias` equals the slot name;
// `id` points at a saved credential row; `kind` is the slot's kind (e.g. "db").
export type ResourceRef = {
  kind: string;
  alias: string;
  id: string;
};

export type NodeDef = {
  id: string;
  type: string;
  config: Record<string, unknown>;
  // alias -> ResourceRef. Absent/empty when the node has no attached bindings.
  bindings?: Record<string, ResourceRef>;
};

// ── Resource bindings: credential store (/db-connections) ───────────
// Allowlisted DB dialects; mirrors app/db/enums.py Dialect.
export type Dialect = "postgresql" | "mysql" | "mssql" | "sqlite";

// What the create form sends. PLAINTEXT password — encrypted server-side; the
// ciphertext is never accepted from, nor returned to, the client.
export type DbConnectionCreate = {
  name: string;
  dialect: Dialect;
  host: string;
  database: string;
  username: string;
  password: string;
  port?: number | null;
  options?: Record<string, unknown> | null;
};

// What GET/POST return — mirrors DbConnectionRead. Deliberately NO password field.
export type DbConnection = {
  id: string;
  name: string;
  dialect_driver: string;
  host: string;
  port: number | null;
  database: string;
  username: string;
  options: Record<string, unknown> | null;
};

// ── Resource bindings: object store (/resources/cloud-services) ─────
// kind "s3". What the create form sends — PLAINTEXT secret key, encrypted
// server-side and never returned. Mirrors CloudServiceCreate.
export type CloudServiceCreate = {
  name: string;
  aws_access_key_id: string;
  aws_secret_access_key: string;
  bucket: string;
  endpoint_url?: string | null;   // null → real AWS
  region_name?: string | null;    // null → boto3 default
};

// What GET/POST return — mirrors CloudServiceRead. No secret field.
export type CloudService = {
  id: string;
  name: string;
  aws_access_key_id: string;
  bucket: string;
  endpoint_url: string | null;
  region_name: string | null;
};

// ── Resource bindings: LLM / Langfuse project (/resources/langfuse-projects) ──
// kind "llm". Create sends PLAINTEXT secret + OpenRouter key, both encrypted
// server-side and never returned. Mirrors LangProjCreate.
export type LangfuseProjectCreate = {
  name: string;
  public_key: string;
  secret_key: string;
  host: string;
  open_router_key: string;
};

// What GET/POST return — mirrors LangProjRead. No keys (public_key is safe to
// show, but the read model omits it today; add here if the API starts returning it).
export type LangfuseProject = {
  id: string;
  name: string;
  host: string;
};

// ── Resource bindings: HTTP auth credential (/resources/http-auth) ──
// kind "http_auth". A discriminated union on `type`; the secret field (token /
// password / key) is sent plaintext once, encrypted server-side, never returned.
// Mirrors AuthConfig in app/workflow_engine/dev/http_schemas.py.
export type HttpAuthType = "bearer" | "basic" | "api_key" | "digest" | "oauth2" | "oauth2_authcode";

export type HttpAuthConfig =
  | { type: "bearer"; token: string }
  | { type: "basic"; username: string; password: string }
  | { type: "api_key"; key: string; name: string; location: "header" | "query" | "cookie" }
  | { type: "digest"; username: string; password: string }
  | { type: "oauth2"; token_url: string; client_id: string; client_secret: string; scope?: string }
  // oauth2_authcode: only the static app config is sent on create; the tokens are
  // filled server-side after the browser login redirect.
  | { type: "oauth2_authcode"; authorization_url: string; token_url: string;
      client_id: string; client_secret: string; scope?: string };

export type HttpAuthCreate = { name: string; config: HttpAuthConfig };

// What GET/POST return — mirrors HttpAuthRead. No secret; `type` is denormalised.
// `status` is set only for oauth2_authcode: "connected" | "needs_login".
export type HttpAuth = { id: string; name: string; type: HttpAuthType; status?: string | null };

// A platform graph-level default binding (from GRAPH_DEFAULT_BINDINGS). The frontend
// renders one graph-level picker per entry; `kind` selects which saved bindings apply.
export type GraphDefaultBinding = {
  alias: string;
  kind: string;
};

export type EdgeDef = {
  from_node_id: string;
  from_slot: string;
  to_node_id: string;
  to_port: string;
};

export type GraphDef = {
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
};

export type GraphPayload = {
  name: string;
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
  // Graph-level bindings (alias -> ResourceRef), e.g. {"store": <s3 ref>}. Absent
  // means the graph uses the platform defaults. Mirrors GraphPayload.resources.
  resources?: Record<string, ResourceRef>;
};

export type GraphSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
  // Non-blocking findings (e.g. a node/subgraph bound to a different object store
  // than the rest of the graph). The graph is still valid; these are advisory.
  warnings: string[];
};

export type GraphListItem = {
  id: string;
  name: string;
  created_at: string;
};

export type GraphFull = {
  id: string;
  name: string;
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
  created_at: string;
  valid: boolean;
  validation_errors: string[];
  warnings: string[];              // advisory, non-blocking (see GraphSaveResponse)
  // Graph-level bindings (alias -> ResourceRef). Absent/empty when the graph uses
  // platform defaults. Requires the backend GET to echo row.resources.
  resources?: Record<string, ResourceRef>;
};

export type RunStartResponse = {
  workflow_id: string;
  graph_id: string;
};

// ── User-defined schemas (/schemas, /schema-types) ─────────────────
// A field's type spec, mirroring the backend stored form (SchemaDefinition.fields):
// a bare scalar/model name ("int", "IntBox"), or a container wrapping another spec.
// Only the "list" container exists today (registry.CONTAINERS).
export type SchemaTypeSpec = string | { container: string; arg: SchemaTypeSpec };

export type SchemaListItem = { id: string; name: string; updated_at: string | null };

// Raw stored schema (GET /schemas/{id}) — fields in spec form, for editing.
export type SchemaDetail = {
  id: string;
  name: string;
  fields: Record<string, SchemaTypeSpec>;
  valid: boolean;
  validation_errors: string[];
};

export type SchemaPayload = { name: string; fields: Record<string, SchemaTypeSpec> };

// Create/update response. Note: a schema with non-fatal errors (cycle, transitive
// unknown ref) still saves and returns 2xx with valid=false; a direct unknown
// field ref 422s and a name clash 409s (both thrown, surfaced via toApiError).
export type SchemaSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
};

// GET /schemas/validate — invalid maps each broken schema name to its errors.
export type SchemaValidateResponse = { valid: boolean; invalid: Record<string, string[]> };

// One entry from the schema catalog (GET /schema-types) — fields rendered as
// display strings ("list[IntBox]"). Drives the type picker and dependency graph.
export type SchemaCatalogField = { name: string; type: string };
export type SchemaCatalogEntry = {
  name: string;
  fields: SchemaCatalogField[];
  category: string; // "developer" | "user"
  // Set when this schema is a registered alias of a generic (FolderRef =
  // "Collection[FileRef]"): the underlying display type. The dependency graph reads
  // it to draw the is-a edges (→ Collection, → the arg) that `fields` can't express.
  alias?: string;
};
export type SchemaCatalog = {
  categories: string[];
  schemas: SchemaCatalogEntry[];
  // Primitive type names (registry.SCALARS / CONTAINERS) — a field whose base type
  // is one of these is a primitive, not a reference to another schema.
  scalars: string[];
  containers: string[];
  // Opaque payload handles: schema name -> palette label ("FileRef" -> "file").
  // The `fields` above are always full; node-facing views (the code editor's field
  // tree) use this to collapse these schemas to their single handle instead.
  opaque_refs: Record<string, string>;
};

// ── User node contracts (/contracts) + dev contract catalog (/contract-types) ─
// A contract maps port/slot names to a schema NAME; config_schema is one schema
// name or null. Mirrors app/api/routers/contracts.py and contracts/catalog.py.
export type ContractCatalogPort = {
  name: string; // port/slot name
  schema: string; // the port's schema name (model.__name__)
  fields: SchemaCatalogField[];
};
export type ContractCatalogEntry = {
  type: string; // contract name
  category: string; // "developer"
  inputs: ContractCatalogPort[];
  outputs: ContractCatalogPort[];
  config_schema: string | null;
  configFields: { kind: string; name: string; label: string; options?: string[]; default?: unknown }[];
};
export type ContractCatalog = { categories: string[]; contracts: ContractCatalogEntry[] };

export type ContractListItem = { id: string; name: string; updated_at: string | null };

// Raw stored contract (GET /contracts/{id}) — ports map name → schema spec (a
// bare schema name, or a container spec {container, arg} like {"container":
// "Collection", "arg": "IntBox"}). config_schema is always a plain schema name.
export type ContractDetail = {
  id: string;
  name: string;
  input_ports: Record<string, SchemaTypeSpec>;
  output_slots: Record<string, SchemaTypeSpec>;
  config_schema: string | null;
  valid: boolean;
  validation_errors: string[];
};

export type ContractPayload = {
  name: string;
  input_ports: Record<string, SchemaTypeSpec>;
  output_slots: Record<string, SchemaTypeSpec>;
  config_schema: string | null;
};

export type ContractSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
};

// GET /contracts/validate — invalid maps each broken contract name to its errors.
export type ContractValidateResponse = { valid: boolean; invalid: Record<string, string[]> };

// ── User nodes (/nodes) ────────────────────────────────────────────
// A user node binds a base node type (a @register_type family, e.g. "Llm") to a
// contract name, plus optional display + config-label + binding-slot metadata.
// Mirrors app/api/routers/user_nodes.py NodeDefinitionPayload.
export type NodeListItem = { id: string; name: string; updated_at: string | null };

// One base node family the user may pick (GET /nodes/base-types). `requires_code`
// gates the Monaco editor — true for every family except the LLM one.
// `code_instructions` is author-facing guidance shown in the editor's Help panel.
export type NodeBaseType = { type: string; requires_code: boolean; code_instructions: string };

export type NodeDefinitionPayload = {
  name: string;
  type: string;
  contract: string;
  label?: string | null;
  description?: string | null;
  config_labels?: Record<string, string> | null; // config field name → nicer label
  binding_kinds?: Record<string, string> | null; // binding alias → kind (db/s3/llm)
  code_submission?: string | null; // user run() snippet; required unless the base type is LLM
  dev?: boolean; // run the snippet in-process on the worker, WITHOUT the docker sandbox
  supported_formats?: string[] | null; // file exts accepted on file-typed inputs (file-ish families)
  emitted_formats?: string[] | null; // file exts the node may emit on file-typed outputs
};

// Raw stored node (GET /nodes/{id}) — for editing, plus its validity.
export type NodeDetail = {
  id: string;
  name: string;
  type: string;
  contract: string;
  label: string | null;
  description: string | null;
  config_labels: Record<string, string> | null;
  binding_kinds: Record<string, string> | null;
  code_submission: string | null;
  dev: boolean;
  supported_formats: string[] | null;
  emitted_formats: string[] | null;
  valid: boolean;
  validation_errors: string[];
};

// create/update carry valid + validation_errors even when the node references a
// broken/missing contract (2xx, flagged invalid); a name clash 409s (thrown).
export type NodeSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
};

// GET /nodes/validate — invalid maps each broken node name to its errors.
export type NodeValidateResponse = { valid: boolean; invalid: Record<string, string[]> };

// ── File uploads (file-input nodes) ────────────────────────────────
// Mirrors app/workflow_engine/schemas/file_schema.py FileRef and the
// cloud_files router's request/response shapes.
export type FileRef = {
  id: string;
  bucket: string;
  key: string;
  filename: string;
  content_type: string;
  size_bytes: number;
};

export type PresignResponse = {
  file_id: string;
  bucket: string;
  key: string;
  upload_url: string;
};

// A folder-input node's attached upload: many FileRefs grouped as one folder.
// Mirrors file_schema.py FolderRef.
export type FolderRef = {
  files: FileRef[];
};

// Folder presign: one upload URL per file (same order as the request's `files`),
// plus the batch_id used to complete the whole folder. Mirrors the cloud_files
// router's FolderPresignResponse.
export type FolderPresignResponse = {
  batch_id: string;
  files_responses: PresignResponse[];
};

// One field's value inside a sink's output: a scalar shown as text, or a FileRef
// (for a cloud-output sink's file field) which the UI renders as a Download button.
export type OutputValue = string | number | boolean | FileRef;

// A sink's output in a run result: a dict of named fields shown in the terminal,
// keyed by field name. Cloud-output sinks include a FileRef-valued field.
export type SinkOutput = Record<string, OutputValue>;

// Backend phase enum — machine-readable workflow state. Stay in sync with
// GrapExecutor.status() in app/workflow_engine/engine/executor.py.
export type RunPhaseBackend =
  | "running"
  | "soft_pausing"
  | "soft_paused"
  | "force_paused"
  | "completed"
  | "failed"
  | "cancelled"
  | "terminated"
  | "timed_out";

// What a blocking user-input node exposes while it waits. `incoming` is the
// upstream payload that arrived at the node (empty for triggers); `node_type` is
// the node type whose config schema the modal form is built from — for a
// subgraph-internal node that's the INNER user node, not the subgraph wrapper.
export type AwaitingEntry = {
  incoming: Record<string, unknown>;
  // The last submission that was refused, echoed back so the modal can show the
  // user what they got wrong. Absent until a submission is rejected.
  rejected?: Record<string, unknown>;
  node_type: string;
};

export type RunStatus = {
  phase: RunPhaseBackend;
  pending: number;
  completed: number;
  pending_nodes: string[];   // node IDs currently in flight  (blue tint)
  completed_nodes: string[]; // node IDs that finished successfully (green tint)
  message: string;
  // node ID -> the awaiting envelope, for user-input nodes currently blocking on
  // the user. Presence here = "this node is asking for input" (grey tint). For a
  // node living inside a subgraph the key is the SUBGRAPH node on the canvas, and
  // node_type is the inner user node's type so the modal can render its form.
  awaiting_input: Record<string, AwaitingEntry>;
  // For a failed run: the node id that raised (from the ApplicationError details).
  failed_node?: string | null;
  // For a completed run: keyed by sink node id → that sink's named-field output
  // (subgraph-internal sinks are prefixed by the subgraph node id, e.g.
  // "sg.inner_sink"). Absent/empty for non-terminal or failed runs.
  result?: Record<string, SinkOutput> | null;
};

// A row from GET /runs/graph/{graph_id} — one past run of a graph. `status` is
// NULL while the run is still live; the terminal columns are filled once the
// router has observed (and cached) a closed workflow.
export type RunSummary = {
  workflow_id: string;
  graph_id: string;
  created_at: string;                       // ISO timestamp; runs are returned most-recent-first
  status?: string | null;                   // completed/failed/cancelled/terminated/timed_out
  failed_node?: string | null;
  error_message?: string | null;
  finished_at?: string | null;
  result?: Record<string, SinkOutput> | null;
};

// One child workflow (subgraphRef fan-in / map fan-out element) spawned by a run,
// as recorded in the child_runs cache. Its child_workflow_id streams from the
// same /runs/{id}/events/stream endpoint as a top-level run.
export type ChildRunSummary = {
  child_workflow_id: string;
  subgraph_id: string;
  root_workflow_id: string;
  parent_workflow_id: string;
  node_id: string;                          // the subgraphRef/map node that spawned it
  item_index?: number | null;               // map fan-out index; null for a plain subgraphRef child
  run_id?: string | null;
  status?: string | null;                   // completed/failed/cancelled/terminated/timed_out; null while live
  error_message?: string | null;
  created_at: string;
  finished_at?: string | null;
};
