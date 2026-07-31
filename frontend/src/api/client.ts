import axios, { AxiosError } from "axios";
import type {
  CloudService,
  CloudServiceCreate,
  DbConnection,
  DbConnectionCreate,
  LangfuseProject,
  LangfuseProjectCreate,
  HttpAuth,
  HttpAuthCreate,
  GraphDefaultBinding,
  FileRef,
  FolderRef,
  FolderPresignResponse,
  GraphFull,
  GraphListItem,
  GraphPayload,
  GraphSaveResponse,
  PresignResponse,
  RunStartResponse,
  RunStatus,
  RunSummary,
  ChildRunSummary,
  SchemaCatalog,
  SchemaDetail,
  SchemaListItem,
  SchemaPayload,
  SchemaSaveResponse,
  SchemaValidateResponse,
  ContractCatalog,
  ContractListItem,
  ContractDetail,
  ContractPayload,
  ContractSaveResponse,
  ContractValidateResponse,
  NodeListItem,
  NodeBaseType,
  NodeDetail,
  NodeDefinitionPayload,
  NodeSaveResponse,
  NodeValidateResponse,
} from "./types";

// Default the API to the SAME host the browser loaded the app from, on the app
// port — so localhost, a LAN IP (192.168.x.x), or any other host all work without
// rebuilding. VITE_API_URL still overrides this (e.g. a real domain behind a proxy).
const apiPort = import.meta.env.VITE_API_PORT ?? "8000";
const baseURL =
  import.meta.env.VITE_API_URL ??
  `${window.location.protocol}//${window.location.hostname}:${apiPort}`;

export const http = axios.create({ baseURL });

export type ApiErrorShape = {
  message: string;
  status?: number;
  validation_errors?: string[];
};

export function toApiError(err: unknown): ApiErrorShape {
  if (err instanceof AxiosError) {
    const status = err.response?.status;
    const detail = err.response?.data?.detail;
    if (detail && typeof detail === "object" && Array.isArray(detail.validation_errors)) {
      return {
        message: detail.error ?? "Validation failed",
        status,
        validation_errors: detail.validation_errors,
      };
    }
    if (typeof detail === "string") return { message: detail, status };
    return { message: err.message, status };
  }
  return { message: err instanceof Error ? err.message : "Unknown error" };
}

// ── Node catalog ───────────────────────────────────────────────────
// Conditional GET: pass the last ETag; the backend returns 304 (empty body)
// when nothing changed, so the caller keeps its current catalog. axios rejects
// 304 by default, so widen validateStatus to accept it.
export type NodeTypesResult = {
  notModified: boolean;
  etag: string | null;
  data: { categories: string[]; nodes: unknown[] } | null;
};
export async function getNodeTypes(etag: string | null): Promise<NodeTypesResult> {
  const r = await http.get("/node-types/", {
    headers: etag ? { "If-None-Match": etag } : undefined,
    validateStatus: (s) => s === 304 || (s >= 200 && s < 300),
  });
  if (r.status === 304) return { notModified: true, etag, data: null };
  return { notModified: false, etag: (r.headers["etag"] as string) ?? null, data: r.data };
}

// ── User-defined schemas (/schemas) + schema catalog (/schema-types) ─
// CRUD over a user's SchemaDefinition rows. create/update may 422 (direct unknown
// field ref) or 409 (name clash) — both thrown; otherwise a 2xx carries valid +
// validation_errors even when the schema is invalid (see SchemaSaveResponse).
export async function listSchemas(): Promise<SchemaListItem[]> {
  const r = await http.get<SchemaListItem[]>("/schemas/");
  return r.data;
}

export async function getSchema(id: string): Promise<SchemaDetail> {
  const r = await http.get<SchemaDetail>(`/schemas/${id}`);
  return r.data;
}

export async function createSchema(body: SchemaPayload): Promise<SchemaSaveResponse> {
  const r = await http.post<SchemaSaveResponse>("/schemas/", body);
  return r.data;
}

export async function updateSchema(id: string, body: SchemaPayload): Promise<SchemaSaveResponse> {
  const r = await http.put<SchemaSaveResponse>(`/schemas/${id}`, body);
  return r.data;
}

export async function deleteSchema(id: string): Promise<void> {
  await http.delete(`/schemas/${id}`);
}

// Full schema catalog (developer + user), fields rendered as display strings.
// Used to populate the type picker and build the dependency graph. No ETag
// handling here — the studio refetches on demand, so a plain 200 is fine.
export async function getSchemaTypes(): Promise<SchemaCatalog> {
  const r = await http.get<SchemaCatalog>("/schema-types/");
  return r.data;
}

// Per-schema validity: invalid maps each broken schema name → its errors (unknown
// refs, bad specs, cycles, or anything downstream). Dev schemas never appear.
// Drives the red flags + Validate all count in the schema studio.
export async function validateSchemas(): Promise<SchemaValidateResponse> {
  const r = await http.get<SchemaValidateResponse>("/schemas/validate");
  return r.data;
}

// ── User node contracts (/contracts) + dev contract catalog (/contract-types) ─
// CRUD over ContractDefinition rows. create/update carry valid + validation_errors
// even when the contract references an unknown schema (2xx, flagged invalid); a
// name clash 409s (thrown). Ports/slots/config reference schema names.
export async function getContractTypes(): Promise<ContractCatalog> {
  const r = await http.get<ContractCatalog>("/contract-types/");
  return r.data;
}

export async function listContracts(): Promise<ContractListItem[]> {
  const r = await http.get<ContractListItem[]>("/contracts/");
  return r.data;
}

export async function getContract(id: string): Promise<ContractDetail> {
  const r = await http.get<ContractDetail>(`/contracts/${id}`);
  return r.data;
}

export async function createContract(body: ContractPayload): Promise<ContractSaveResponse> {
  const r = await http.post<ContractSaveResponse>("/contracts/", body);
  return r.data;
}

export async function updateContract(id: string, body: ContractPayload): Promise<ContractSaveResponse> {
  const r = await http.put<ContractSaveResponse>(`/contracts/${id}`, body);
  return r.data;
}

export async function deleteContract(id: string): Promise<void> {
  await http.delete(`/contracts/${id}`);
}

// Per-contract validity: invalid maps each broken contract name → its errors
// (e.g. a port referencing a schema that no longer builds). Dev contracts never
// appear. Drives the red flags + Validate all count in the contract studio.
export async function validateContracts(): Promise<ContractValidateResponse> {
  const r = await http.get<ContractValidateResponse>("/contracts/validate");
  return r.data;
}

// ── User nodes (/nodes) ────────────────────────────────────────────
// CRUD over NodeUserDefinition rows. A node binds a base type to a contract name;
// create/update carry valid + validation_errors even when the node is stored-but-
// broken (2xx). A name clash 409s; renaming on update 409s (both thrown).
export async function getNodeBaseTypes(): Promise<NodeBaseType[]> {
  const r = await http.get<NodeBaseType[]>("/nodes/base-types");
  return r.data;
}

export async function listNodes(): Promise<NodeListItem[]> {
  const r = await http.get<NodeListItem[]>("/nodes/");
  return r.data;
}

export async function getNode(id: string): Promise<NodeDetail> {
  const r = await http.get<NodeDetail>(`/nodes/${id}`);
  return r.data;
}

export async function createNode(body: NodeDefinitionPayload): Promise<NodeSaveResponse> {
  const r = await http.post<NodeSaveResponse>("/nodes/", body);
  return r.data;
}

export async function updateNode(id: string, body: NodeDefinitionPayload): Promise<NodeSaveResponse> {
  const r = await http.put<NodeSaveResponse>(`/nodes/${id}`, body);
  return r.data;
}

export async function deleteNode(id: string): Promise<void> {
  await http.delete(`/nodes/${id}`);
}

// Per-node validity: invalid maps each broken node name → its errors (missing/
// broken contract, bad structure). Drives the red flags + Validate all count.
export async function validateNodes(): Promise<NodeValidateResponse> {
  const r = await http.get<NodeValidateResponse>("/nodes/validate");
  return r.data;
}

// ── Graphs ─────────────────────────────────────────────────────────
export async function listGraphs(): Promise<GraphListItem[]> {
  const r = await http.get<GraphListItem[]>("/graphs/");
  return r.data;
}

export async function getGraph(id: string): Promise<GraphFull> {
  const r = await http.get<GraphFull>(`/graphs/${id}`);
  return r.data;
}

export async function createGraph(body: GraphPayload): Promise<GraphSaveResponse> {
  const r = await http.post<GraphSaveResponse>("/graphs/", body);
  return r.data;
}

export async function updateGraph(id: string, body: GraphPayload): Promise<GraphSaveResponse> {
  const r = await http.put<GraphSaveResponse>(`/graphs/${id}`, body);
  return r.data;
}

export async function deleteGraph(id: string): Promise<void> {
  await http.delete(`/graphs/${id}`);
}

// ── Subgraphs (reusable child workflows) ───────────────────────────
// Same payload/response shapes as graphs; they live under /subgraphs and show up
// in the node palette (GET /node-types) as draggable "base_subgraph.{id}" nodes.
export async function listSubgraphs(): Promise<GraphListItem[]> {
  const r = await http.get<GraphListItem[]>("/subgraphs/");
  return r.data;
}

export async function getSubgraph(id: string): Promise<GraphFull> {
  const r = await http.get<GraphFull>(`/subgraphs/${id}`);
  return r.data;
}

export async function createSubgraph(body: GraphPayload): Promise<GraphSaveResponse> {
  const r = await http.post<GraphSaveResponse>("/subgraphs/", body);
  return r.data;
}

export async function updateSubgraph(id: string, body: GraphPayload): Promise<GraphSaveResponse> {
  const r = await http.put<GraphSaveResponse>(`/subgraphs/${id}`, body);
  return r.data;
}

export async function deleteSubgraph(id: string): Promise<void> {
  await http.delete(`/subgraphs/${id}`);
}

// ── Resource bindings: credential stores (/resources/*) ────────────
// The secret is sent plaintext once on create, encrypted server-side, and is
// NEVER returned — every read shape omits it. Each kind has its own subroute.
export async function listDbConnections(): Promise<DbConnection[]> {
  const r = await http.get<DbConnection[]>("/resources/db-connections");
  return r.data;
}

export async function createDbConnection(body: DbConnectionCreate): Promise<DbConnection> {
  const r = await http.post<DbConnection>("/resources/db-connections", body);
  return r.data;
}

export async function deleteDbConnection(id: string): Promise<void> {
  await http.delete(`/resources/db-connections/${id}`);
}

export async function listCloudServices(): Promise<CloudService[]> {
  const r = await http.get<CloudService[]>("/resources/cloud-services");
  return r.data;
}

export async function createCloudService(body: CloudServiceCreate): Promise<CloudService> {
  const r = await http.post<CloudService>("/resources/cloud-services", body);
  return r.data;
}

export async function deleteCloudService(id: string): Promise<void> {
  await http.delete(`/resources/cloud-services/${id}`);
}

export async function listLangfuseProjects(): Promise<LangfuseProject[]> {
  const r = await http.get<LangfuseProject[]>("/resources/langfuse-projects");
  return r.data;
}

export async function createLangfuseProject(body: LangfuseProjectCreate): Promise<LangfuseProject> {
  const r = await http.post<LangfuseProject>("/resources/langfuse-projects", body);
  return r.data;
}

export async function deleteLangfuseProject(id: string): Promise<void> {
  await http.delete(`/resources/langfuse-projects/${id}`);
}

export async function listHttpAuth(): Promise<HttpAuth[]> {
  const r = await http.get<HttpAuth[]>("/resources/http-auth");
  return r.data;
}

export async function createHttpAuth(body: HttpAuthCreate): Promise<HttpAuth> {
  const r = await http.post<HttpAuth>("/resources/http-auth", body);
  return r.data;
}

export async function deleteHttpAuth(id: string): Promise<void> {
  await http.delete(`/resources/http-auth/${id}`);
}

// Start the oauth2_authcode login: returns the provider URL to send the browser to.
export async function authorizeHttpAuth(id: string): Promise<{ authorize_url: string }> {
  const r = await http.get<{ authorize_url: string }>(`/resources/http-auth/${id}/authorize`);
  return r.data;
}

export async function listGraphDefaults(): Promise<GraphDefaultBinding[]> {
  const r = await http.get<GraphDefaultBinding[]>("/resources/graph-defaults");
  return r.data;
}

// ── Runs ───────────────────────────────────────────────────────────
export async function startRun(graphId: string): Promise<RunStartResponse> {
  const r = await http.post<RunStartResponse>("/runs/", null, { params: { graph_id: graphId } });
  return r.data;
}

export async function getRunStatus(workflowId: string): Promise<RunStatus> {
  const r = await http.get<RunStatus>(`/runs/${workflowId}/status`);
  return r.data;
}

// Presigned URL to download a sink's file output (cloud-output sinks only).
// The URL points straight at storage and forces a download with the original name.
export async function getDownloadUrl(
  workflowId: string,
  nodeId: string,
): Promise<{ url: string }> {
  const r = await http.get<{ url: string }>(`/runs/${workflowId}/download/${nodeId}`);
  return r.data;
}

// Absolute URL for the run's Temporal event stream (SSE). EventSource needs a
// full URL — it can't ride the axios `http` instance / relative baseURL.
export function runEventsStreamUrl(workflowId: string): string {
  return `${baseURL}/runs/${workflowId}/events/stream`;
}

// Past runs of a graph, most recently started first (backend orders by created_at desc).
export async function listRuns(graphId: string): Promise<RunSummary[]> {
  const r = await http.get<RunSummary[]>(`/runs/graph/${graphId}`);
  return r.data;
}

// Immediate child workflows of a run (one drill-down level). Populated by the
// backfill as the parent's event stream is consumed, so the list grows while a
// run is live. Ordered by map index then start time.
export async function listChildRuns(parentWorkflowId: string): Promise<ChildRunSummary[]> {
  const r = await http.get<ChildRunSummary[]>(`/child-runs/parent/${parentWorkflowId}`);
  return r.data;
}

// Every recorded run of a subgraph across all parents — the "open subgraph → past
// runs" library view.
export async function listSubgraphRuns(subgraphId: string): Promise<ChildRunSummary[]> {
  const r = await http.get<ChildRunSummary[]>(`/child-runs/subgraph/${subgraphId}`);
  return r.data;
}

// Delete all run history for a graph. The backend terminates any still-open
// workflow first. Returns how many rows were deleted.
export async function clearRuns(graphId: string): Promise<{ deleted: number }> {
  const r = await http.delete<{ deleted: number }>(`/runs/graph/${graphId}`);
  return r.data;
}

export async function pauseRun(workflowId: string): Promise<void> {
  await http.post(`/runs/${workflowId}/pause`);
}

export async function forcePauseRun(workflowId: string): Promise<void> {
  await http.post(`/runs/${workflowId}/force-pause`);
}

export async function resumeRun(workflowId: string): Promise<void> {
  await http.post(`/runs/${workflowId}/resume`);
}

export async function cancelRun(workflowId: string): Promise<void> {
  await http.post(`/runs/${workflowId}/cancel`);
}

// Forcefully terminate the workflow on Temporal (kills it immediately, unlike
// the cooperative cancel). No-ops server-side if the run already finished.
export async function terminateRun(workflowId: string): Promise<void> {
  await http.post(`/runs/${workflowId}/terminate`);
}

// Deliver a user-input node's runtime config to a workflow that's blocking on
// it. `value` is the node's config payload, e.g. { number, name } or { condition }.
export async function provideInput(
  workflowId: string,
  nodeId: string,
  value: Record<string, unknown>,
): Promise<void> {
  await http.post(`/runs/${workflowId}/input`, { node_id: nodeId, value });
}

// ── File uploads (file-input nodes) ────────────────────────────────
// Three-step flow: presign → PUT bytes straight to MinIO → complete.
// Requires the graph + node to already exist server-side (presign 404s otherwise).
export async function presignUpload(
  graphId: string,
  nodeId: string,
  body: { filename: string; content_type: string; size_bytes: number },
): Promise<PresignResponse> {
  const r = await http.post<PresignResponse>(
    `/graphs/${graphId}/nodes/${nodeId}/files:presign`,
    body,
  );
  return r.data;
}

// PUT the raw bytes straight to MinIO via the presigned URL — not the API, so a
// bare axios call (no baseURL, no interceptors). The Content-Type MUST match the
// value sent to presign; it's baked into the signature and MinIO rejects a mismatch.
export async function putFileToStorage(
  uploadUrl: string,
  file: File,
  contentType: string,
): Promise<void> {
  await axios.put(uploadUrl, file, { headers: { "Content-Type": contentType } });
}

// Confirm the upload: backend HeadObjects the key and flips the row to `uploaded`.
export async function completeUpload(
  graphId: string,
  nodeId: string,
  fileId: string,
): Promise<FileRef> {
  const r = await http.post<FileRef>(
    `/graphs/${graphId}/nodes/${nodeId}/files/${fileId}:complete`,
  );
  return r.data;
}

// The node's current uploaded file, or null. Lets the node show its attached
// file after a reload (the FileRef isn't stored in node config).
export async function getCurrentFile(
  graphId: string,
  nodeId: string,
): Promise<FileRef | null> {
  const r = await http.get<FileRef | null>(`/graphs/${graphId}/nodes/${nodeId}/files`);
  return r.data;
}

// ── Folder uploads (folder-input nodes) ────────────────────────────
// Same presign → PUT → complete flow as a single file, but the whole folder is
// presigned at once. Each entry's `filename` MUST be the file's path RELATIVE to
// the picked folder (from File.webkitRelativePath), so the backend preserves the
// directory layout under the batch (uploads/.../{batch_id}/{relpath}).
export async function presignFolderUpload(
  graphId: string,
  nodeId: string,
  files: { filename: string; content_type: string; size_bytes: number }[],
): Promise<FolderPresignResponse> {
  const r = await http.post<FolderPresignResponse>(
    `/graphs/${graphId}/nodes/${nodeId}/files:presign`,
    { files },
  );
  return r.data;
}

// Complete a folder upload. The path id is the batch_id (not a file id); the
// backend verifies every object landed and returns the assembled FolderRef.
export async function completeFolderUpload(
  graphId: string,
  nodeId: string,
  batchId: string,
): Promise<FolderRef> {
  const r = await http.post<FolderRef>(
    `/graphs/${graphId}/nodes/${nodeId}/files/${batchId}:complete`,
  );
  return r.data;
}

// The node's current uploaded folder, or null (folder-input nodes). Same endpoint
// as getCurrentFile, but the node returns a FolderRef.
export async function getCurrentFolder(
  graphId: string,
  nodeId: string,
): Promise<FolderRef | null> {
  const r = await http.get<FolderRef | null>(`/graphs/${graphId}/nodes/${nodeId}/files`);
  return r.data;
}
