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
  listHttpAuth, createHttpAuth, deleteHttpAuth, authorizeHttpAuth,
} from "../api/client";
import type {
  DbConnection, CloudService, LangfuseProject, Dialect,
  HttpAuth, HttpAuthConfig,
} from "../api/types";

export type FieldDef = {
  name: string;
  label: string;
  type: "text" | "password" | "number" | "select";
  options?: string[];
  required?: boolean;
  placeholder?: string;
  // Conditional field: rendered/validated only when the current form value of
  // `field` is one of `in`. Lets one kind (e.g. http_auth) swap its fields based
  // on a `type` dropdown. Absent ⇒ always shown.
  showIf?: { field: string; in: string[] };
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
  // Optional: run after a successful create (e.g. kick off an OAuth redirect).
  onCreated?: (r: R) => void | Promise<void>;
  // Optional: a per-row action button in the bindings list (e.g. "Log in").
  rowAction?: (r: R) => { label: string; run: () => void } | null;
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

// Build the discriminated AuthConfig the API expects from the flat form strings.
// The visible fields are gated by `showIf` (see the http_auth def), so only the
// selected type's inputs are ever present.
function httpAuthConfig(f: Form): HttpAuthConfig {
  switch (f.type) {
    case "bearer": return { type: "bearer", token: f.token };
    case "basic":  return { type: "basic", username: f.username.trim(), password: f.password };
    case "digest": return { type: "digest", username: f.username.trim(), password: f.password };
    case "api_key": return {
      type: "api_key",
      key: f.key,
      name: f.header_name?.trim() || "X-API-Key",   // config.name = the header/param name
      location: (f.location as "header" | "query" | "cookie") || "header",
    };
    case "oauth2": return {
      type: "oauth2",
      token_url: f.token_url.trim(),
      client_id: f.client_id.trim(),
      client_secret: f.client_secret,
      scope: f.scope?.trim() || undefined,
    };
    case "oauth2_authcode": return {
      type: "oauth2_authcode",
      authorization_url: f.authorization_url.trim(),
      token_url: f.token_url.trim(),
      client_id: f.client_id.trim(),
      client_secret: f.client_secret,
      scope: f.scope?.trim() || undefined,
    };
    default: throw new Error(`unknown auth type: ${f.type}`);
  }
}

const AUTH_TYPES = ["bearer", "basic", "api_key", "digest", "oauth2", "oauth2_authcode"];

// oauth2_authcode: fetch the provider URL, then send the browser off to log in.
async function startHttpLogin(id: string) {
  const { authorize_url } = await authorizeHttpAuth(id);
  window.location.assign(authorize_url);
}

const http_auth: KindDef<HttpAuth> = {
  kind: "http_auth",
  label: "HTTP auth",
  colour: "#0ea5e9",
  fg: "#062a3d",
  fields: [
    { name: "name", label: "Name", type: "text", required: true, placeholder: "alias name" },
    { name: "type", label: "Auth type", type: "select", options: AUTH_TYPES, required: true },
    // bearer
    { name: "token", label: "Token", type: "password", required: true, showIf: { field: "type", in: ["bearer"] } },
    // basic / digest
    { name: "username", label: "Username", type: "text", required: true, showIf: { field: "type", in: ["basic", "digest"] } },
    { name: "password", label: "Password", type: "password", required: true, showIf: { field: "type", in: ["basic", "digest"] } },
    // api_key
    { name: "key", label: "API key", type: "password", required: true, showIf: { field: "type", in: ["api_key"] } },
    { name: "header_name", label: "Header / param name", type: "text", placeholder: "X-API-Key", showIf: { field: "type", in: ["api_key"] } },
    { name: "location", label: "Send in", type: "select", options: ["header", "query", "cookie"], showIf: { field: "type", in: ["api_key"] } },
    // oauth2_authcode (user login) — needs the provider's authorization endpoint too
    { name: "authorization_url", label: "Authorization URL", type: "text", required: true, placeholder: "https://issuer/oauth/authorize", showIf: { field: "type", in: ["oauth2_authcode"] } },
    // oauth2 (client credentials) + oauth2_authcode share these
    { name: "token_url", label: "Token URL", type: "text", required: true, placeholder: "https://issuer/oauth/token", showIf: { field: "type", in: ["oauth2", "oauth2_authcode"] } },
    { name: "client_id", label: "Client ID", type: "text", required: true, showIf: { field: "type", in: ["oauth2", "oauth2_authcode"] } },
    { name: "client_secret", label: "Client secret", type: "password", required: true, showIf: { field: "type", in: ["oauth2", "oauth2_authcode"] } },
    { name: "scope", label: "Scope", type: "text", placeholder: "read:data", showIf: { field: "type", in: ["oauth2", "oauth2_authcode"] } },
  ],
  list: listHttpAuth,
  create: (f) => createHttpAuth({ name: f.name.trim(), config: httpAuthConfig(f) }),
  remove: deleteHttpAuth,
  meta: (r) => `http · ${r.type}${r.type === "oauth2_authcode" ? ` (${r.status ?? "needs_login"})` : ""}`,
  details: (r) => [["type", r.type], ...(r.type === "oauth2_authcode" ? [["status", r.status ?? "needs_login"] as [string, string]] : [])],
  // After creating a login binding, immediately send the user to the provider.
  onCreated: (r) => { if (r.type === "oauth2_authcode") return startHttpLogin(r.id); },
  // Let the user (re)start the login from the list.
  rowAction: (r) => r.type === "oauth2_authcode"
    ? { label: r.status === "connected" ? "Reconnect" : "Log in", run: () => void startHttpLogin(r.id) }
    : null,
};

// The registry. Key order here is the order kinds appear in the "New binding" picker.
export const BINDING_KINDS = { db, s3, llm, http_auth } as const;

export type BindingKind = keyof typeof BINDING_KINDS;

export const KINDS = Object.keys(BINDING_KINDS) as BindingKind[];

// Narrowing helper: the stored row's `kind` is a plain string in some call sites
// (e.g. a ResourceRef); this returns the matching def (or undefined).
export function kindDef(kind: string): KindDef<ReadBase> | undefined {
  return (BINDING_KINDS as unknown as Record<string, KindDef<ReadBase>>)[kind];
}
