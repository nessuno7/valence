// ── Binding-kind registry ──────────────────────────────────────────
// One entry per binding kind = the SINGLE place the UI learns about a kind.
// The store (list/create/remove), the Bindings menu (form + badge), and the node
// slot chips (colour + details) all read from here. Adding a kind = one entry
// below + its api-client fns + its `api/types` shapes. No `if (kind === …)`
// branches anywhere else.
import {
  listDbConnections, createDbConnection, deleteDbConnection,
  listCloudServices, createCloudService, deleteCloudService,
  listLangfuseProjects, createLangfuseProject, deleteLangfuseProject,
} from "../api/client";
import type {
  DbConnection, CloudService, LangfuseProject, Dialect,
} from "../api/types";

export type FieldDef = {
  name: string;
  label: string;
  type: "text" | "password" | "number" | "select";
  options?: string[];
  required?: boolean;
  placeholder?: string;
};

// A saved row as returned by the API, always carrying at least id + name.
type ReadBase = { id: string; name: string };

// `create` takes the raw form strings and builds its own typed payload, so the
// store never has to know a kind's body shape.
type Form = Record<string, string>;

export type KindDef<R extends ReadBase> = {
  kind: string;
  label: string;
  colour: string;              // badge / slot-chip background
  fg: string;                  // text colour that reads on `colour`
  fields: FieldDef[];
  list: () => Promise<R[]>;
  create: (form: Form) => Promise<R>;
  remove: (id: string) => Promise<void>;
  meta: (r: R) => string;                    // one-line summary (list + picker)
  details: (r: R) => Array<[string, string]>; // rows for the slot popover
};

const DIALECTS: Dialect[] = ["postgresql", "mysql", "mssql", "sqlite"];

const db: KindDef<DbConnection> = {
  kind: "db",
  label: "Database",
  colour: "#3b82f6",
  fg: "#ffffff",
  fields: [
    { name: "name", label: "Name", type: "text", required: true, placeholder: "Sales Prod" },
    { name: "dialect", label: "Dialect", type: "select", options: DIALECTS, required: true },
    { name: "host", label: "Host", type: "text", required: true, placeholder: "db.example.com" },
    { name: "port", label: "Port", type: "number", placeholder: "(driver default)" },
    { name: "database", label: "Database", type: "text", required: true },
    { name: "username", label: "Username", type: "text", required: true },
    { name: "password", label: "Password", type: "password", required: true },
  ],
  list: listDbConnections,
  create: (f) => createDbConnection({
    name: f.name.trim(),
    dialect: f.dialect as Dialect,
    host: f.host.trim(),
    database: f.database.trim(),
    username: f.username.trim(),
    password: f.password,
    port: f.port?.trim() ? Number(f.port) : null,
  }),
  remove: deleteDbConnection,
  meta: (r) => `${r.dialect_driver} · ${r.username}@${r.host}${r.port != null ? `:${r.port}` : ""}/${r.database}`,
  details: (r) => [
    ["driver", r.dialect_driver],
    ["host", `${r.host}${r.port != null ? `:${r.port}` : ""}`],
    ["database", r.database],
    ["username", r.username],
  ],
};

const s3: KindDef<CloudService> = {
  kind: "s3",
  label: "Object store (S3)",
  colour: "#10b981",
  fg: "#062e22",
  fields: [
    { name: "name", label: "Name", type: "text", required: true, placeholder: "My AWS" },
    { name: "bucket", label: "Bucket", type: "text", required: true, placeholder: "my-bucket" },
    { name: "aws_access_key_id", label: "Access key ID", type: "text", required: true },
    { name: "aws_secret_access_key", label: "Secret access key", type: "password", required: true },
    { name: "endpoint_url", label: "Endpoint URL", type: "text", placeholder: "(blank → real AWS; set for MinIO/R2)" },
    { name: "region_name", label: "Region", type: "text", placeholder: "(blank → default)" },
  ],
  list: listCloudServices,
  create: (f) => createCloudService({
    name: f.name.trim(),
    bucket: f.bucket.trim(),
    aws_access_key_id: f.aws_access_key_id.trim(),
    aws_secret_access_key: f.aws_secret_access_key,
    endpoint_url: f.endpoint_url?.trim() || null,
    region_name: f.region_name?.trim() || null,
  }),
  remove: deleteCloudService,
  meta: (r) => `s3 · ${r.bucket}${r.endpoint_url ? ` @ ${r.endpoint_url}` : " (AWS)"}`,
  details: (r) => [
    ["bucket", r.bucket],
    ["endpoint", r.endpoint_url ?? "(AWS)"],
    ["region", r.region_name ?? "(default)"],
  ],
};

const llm: KindDef<LangfuseProject> = {
  kind: "llm",
  label: "LLM (Langfuse + OpenRouter)",
  colour: "#f5de10",
  fg: "#1a1a1a",
  fields: [
    { name: "name", label: "Name", type: "text", required: true, placeholder: "My Langfuse project" },
    { name: "public_key", label: "Langfuse public key", type: "text", required: true, placeholder: "pk-lf-…" },
    { name: "secret_key", label: "Langfuse secret key", type: "password", required: true, placeholder: "sk-lf-…" },
    { name: "host", label: "Langfuse host", type: "text", required: true, placeholder: "https://cloud.langfuse.com" },
    { name: "open_router_key", label: "OpenRouter API key", type: "password", required: true, placeholder: "sk-or-…" },
  ],
  list: listLangfuseProjects,
  create: (f) => createLangfuseProject({
    name: f.name.trim(),
    public_key: f.public_key.trim(),
    secret_key: f.secret_key,
    host: f.host.trim(),
    open_router_key: f.open_router_key,
  }),
  remove: deleteLangfuseProject,
  meta: (r) => `llm · ${r.host}`,
  details: (r) => [["host", r.host]],
};

// The registry. Key order here is the order kinds appear in the "New binding" picker.
export const BINDING_KINDS = { db, s3, llm } as const;

export type BindingKind = keyof typeof BINDING_KINDS;

export const KINDS = Object.keys(BINDING_KINDS) as BindingKind[];

// Narrowing helper: the stored row's `kind` is a plain string in some call sites
// (e.g. a ResourceRef); this returns the matching def (or undefined).
export function kindDef(kind: string): KindDef<ReadBase> | undefined {
  return (BINDING_KINDS as unknown as Record<string, KindDef<ReadBase>>)[kind];
}
