// Mirrors app/workflow_engine/core/{node,edge,graph}.py and the /graphs, /runs router shapes.

export type NodeDef = {
  id: string;
  type: string;
  config: Record<string, unknown>;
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
};

export type GraphSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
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
};

export type RunStartResponse = {
  workflow_id: string;
  graph_id: string;
};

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

// A single sink's output in a run result: either a plain message string (most
// sinks) or a FileRef for a cloud-output sink (v1_file_download_sink), which the
// UI renders as a Download button.
export type OutputValue = string | FileRef;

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

export type RunStatus = {
  phase: RunPhaseBackend;
  pending: number;
  completed: number;
  pending_nodes: string[];   // node IDs currently in flight  (blue tint)
  completed_nodes: string[]; // node IDs that finished successfully (green tint)
  message: string;
  // node ID -> upstream payload, for user-input nodes currently blocking on
  // the user. Presence here = "this node is asking for input" (grey tint).
  awaiting_input: Record<string, Record<string, unknown>>;
  // For a failed run: the node id that raised (from the ApplicationError details).
  failed_node?: string | null;
  // For a completed run: the workflow return value, keyed by sink node id →
  // that sink's output (message string, or a FileRef for cloud-output sinks).
  // Absent/empty for non-terminal or failed runs.
  result?: Record<string, OutputValue> | null;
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
  result?: Record<string, OutputValue> | null;
};
