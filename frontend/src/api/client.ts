import axios, { AxiosError } from "axios";
import type {
  GraphFull,
  GraphListItem,
  GraphPayload,
  GraphSaveResponse,
  RunStartResponse,
  RunStatus,
  RunSummary,
} from "./types";

const baseURL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";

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
export async function getNodeTypes(): Promise<{ categories: string[]; nodes: unknown[] }> {
  const r = await http.get("/node-types/");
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

// ── Runs ───────────────────────────────────────────────────────────
export async function startRun(graphId: string): Promise<RunStartResponse> {
  const r = await http.post<RunStartResponse>("/runs/", null, { params: { graph_id: graphId } });
  return r.data;
}

export async function getRunStatus(workflowId: string): Promise<RunStatus> {
  const r = await http.get<RunStatus>(`/runs/${workflowId}/status`);
  return r.data;
}

// Past runs of a graph, most recently started first (backend orders by created_at desc).
export async function listRuns(graphId: string): Promise<RunSummary[]> {
  const r = await http.get<RunSummary[]>(`/runs/graph/${graphId}`);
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
