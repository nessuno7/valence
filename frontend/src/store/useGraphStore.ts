import { create } from "zustand";
import {
  applyEdgeChanges,
  applyNodeChanges,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
  type Connection,
  addEdge,
} from "@xyflow/react";
import type { EdgeDef, GraphPayload, NodeDef, RunPhaseBackend } from "../api/types";
import { getSpec } from "../nodes/catalog";
import type { PipelineNodeData } from "../nodes";

export type PipelineRFNode = Node<PipelineNodeData, "pipeline">;
export type PipelineRFEdge = Edge<{ from_slot: string; to_port: string }>;

type RunPhase = "idle" | "running" | "completed" | "failed" | "paused" | "cancelled";

export type RunState = {
  workflowId: string | null;
  phase: RunPhase;
  message: string | null;
  completedTasks: number | null;
  pendingTasks: number | null;
  // Per-node id lists for canvas tinting. Empty arrays = no tint (white).
  pendingNodeIds: string[];
  completedNodeIds: string[];
  error: string | null;
};

const initialRun: RunState = {
  workflowId: null,
  phase: "idle",
  message: null,
  completedTasks: null,
  pendingTasks: null,
  pendingNodeIds: [],
  completedNodeIds: [],
  error: null,
};

type StoreState = {
  nodes: PipelineRFNode[];
  edges: PipelineRFEdge[];

  loadedGraphId: string | null;
  graphName: string;
  selectedNodeId: string | null;

  validationErrors: string[];
  apiError: string | null;

  run: RunState;

  // node/edge mutations
  onNodesChange: (changes: NodeChange<PipelineRFNode>[]) => void;
  onEdgesChange: (changes: EdgeChange<PipelineRFEdge>[]) => void;
  onConnect: (conn: Connection) => void;

  addNodeOfType: (nodeType: string, position: { x: number; y: number }) => void;
  setSelectedNode: (id: string | null) => void;
  updateNodeConfig: (nodeId: string, patch: Record<string, unknown>) => void;

  // graph-level
  setGraphName: (name: string) => void;
  setLoadedGraph: (
    id: string,
    name: string,
    nodes: PipelineRFNode[],
    edges: PipelineRFEdge[],
  ) => void;
  clearGraph: () => void;
  setValidationErrors: (errors: string[]) => void;
  setApiError: (msg: string | null) => void;

  // run state
  setRunStarted: (workflowId: string) => void;
  setRunStatus: (
    phase: RunPhaseBackend,
    message: string,
    completed: number,
    pending: number,
    pendingNodes: string[],
    completedNodes: string[],
  ) => void;
  setRunError: (msg: string) => void;
  resetRun: () => void;

  // serialization helpers
  toPayload: () => GraphPayload;
};

let nodeCounter = 0;
function nextNodeId(prefix: string): string {
  nodeCounter += 1;
  return `${prefix}_${nodeCounter}_${Math.random().toString(36).slice(2, 6)}`;
}

// Map the backend's structured phase enum to the UI's coarser phase enum.
// The UI collapses soft_paused / soft_pausing / force_paused into a single
// "paused" so the Resume button activates immediately on pause.
function mapPhase(backendPhase: RunPhaseBackend): RunPhase {
  switch (backendPhase) {
    case "running":       return "running";
    case "soft_pausing":
    case "soft_paused":
    case "force_paused":  return "paused";
    case "completed":     return "completed";
    case "failed":        return "failed";
  }
}

export const useGraphStore = create<StoreState>((set, get) => ({
  nodes: [],
  edges: [],
  loadedGraphId: null,
  graphName: "",
  selectedNodeId: null,
  validationErrors: [],
  apiError: null,
  run: initialRun,

  onNodesChange: (changes) =>
    set((s) => ({ nodes: applyNodeChanges(changes, s.nodes) as PipelineRFNode[] })),

  onEdgesChange: (changes) =>
    set((s) => ({ edges: applyEdgeChanges(changes, s.edges) as PipelineRFEdge[] })),

  onConnect: (conn) => {
    if (!conn.sourceHandle || !conn.targetHandle) return; // backend requires named slot/port
    const edge: PipelineRFEdge = {
      id: `e_${conn.source}_${conn.sourceHandle}__${conn.target}_${conn.targetHandle}`,
      source: conn.source!,
      target: conn.target!,
      sourceHandle: conn.sourceHandle,
      targetHandle: conn.targetHandle,
      data: { from_slot: conn.sourceHandle, to_port: conn.targetHandle },
    };
    set((s) => ({ edges: addEdge(edge, s.edges) as PipelineRFEdge[] }));
  },

  addNodeOfType: (nodeType, position) => {
    const spec = getSpec(nodeType);
    if (!spec) return;
    const id = nextNodeId(spec.category);
    const config: Record<string, unknown> = {};
    for (const f of spec.configFields) {
      if (f.default !== undefined) config[f.name] = f.default;
    }
    const newNode: PipelineRFNode = {
      id,
      type: "pipeline",
      position,
      data: { nodeType, config },
    };
    set((s) => ({ nodes: [...s.nodes, newNode], selectedNodeId: id }));
  },

  setSelectedNode: (id) => set({ selectedNodeId: id }),

  updateNodeConfig: (nodeId, patch) =>
    set((s) => ({
      nodes: s.nodes.map((n) =>
        n.id === nodeId
          ? { ...n, data: { ...n.data, config: { ...n.data.config, ...patch } } }
          : n,
      ),
    })),

  setGraphName: (name) => set({ graphName: name }),

  setLoadedGraph: (id, name, nodes, edges) =>
    set({
      loadedGraphId: id,
      graphName: name,
      nodes,
      edges,
      selectedNodeId: null,
      validationErrors: [],
      apiError: null,
      run: initialRun,
    }),

  clearGraph: () =>
    set({
      nodes: [],
      edges: [],
      loadedGraphId: null,
      graphName: "",
      selectedNodeId: null,
      validationErrors: [],
      apiError: null,
      run: initialRun,
    }),

  setValidationErrors: (errors) => set({ validationErrors: errors }),
  setApiError: (msg) => set({ apiError: msg }),

  setRunStarted: (workflowId) =>
    set({
      run: {
        workflowId,
        phase: "running",
        message: "started",
        completedTasks: 0,
        pendingTasks: 0,
        pendingNodeIds: [],
        completedNodeIds: [],
        error: null,
      },
    }),

  setRunStatus: (phase, message, completed, pending, pendingNodes, completedNodes) =>
    set((s) => ({
      run: {
        ...s.run,
        phase: mapPhase(phase),
        message,
        completedTasks: completed,
        pendingTasks: pending,
        pendingNodeIds: pendingNodes,
        completedNodeIds: completedNodes,
        error: null,
      },
    })),

  setRunError: (msg) =>
    set((s) => ({ run: { ...s.run, error: msg } })),

  resetRun: () => set({ run: initialRun }),

  toPayload: () => {
    const { nodes, edges, graphName } = get();
    const nodeDict: Record<string, NodeDef> = {};
    for (const n of nodes) {
      nodeDict[n.id] = {
        id: n.id,
        type: n.data.nodeType,
        config: n.data.config ?? {},
      };
    }
    const edgeList: EdgeDef[] = edges
      .filter((e) => e.sourceHandle && e.targetHandle)
      .map((e) => ({
        from_node_id: e.source,
        from_slot: e.sourceHandle as string,
        to_node_id: e.target,
        to_port: e.targetHandle as string,
      }));
    return { name: graphName, nodes: nodeDict, edges: edgeList };
  },
}));

// Deserialize backend GraphFull → React Flow nodes/edges with auto-layout.
export function deserializeGraph(
  nodesDict: Record<string, NodeDef>,
  edges: EdgeDef[],
): { nodes: PipelineRFNode[]; edges: PipelineRFEdge[] } {
  const positions = autoLayout(nodesDict, edges);
  const rfNodes: PipelineRFNode[] = Object.values(nodesDict).map((n) => ({
    id: n.id,
    type: "pipeline",
    position: positions[n.id] ?? { x: 0, y: 0 },
    data: { nodeType: n.type, config: (n.config ?? {}) as Record<string, unknown> },
  }));
  const rfEdges: PipelineRFEdge[] = edges.map((e) => ({
    id: `e_${e.from_node_id}_${e.from_slot}__${e.to_node_id}_${e.to_port}`,
    source: e.from_node_id,
    target: e.to_node_id,
    sourceHandle: e.from_slot,
    targetHandle: e.to_port,
    data: { from_slot: e.from_slot, to_port: e.to_port },
  }));
  return { nodes: rfNodes, edges: rfEdges };
}

// Simple longest-path layering. Good enough for the small graphs in v1.
function autoLayout(
  nodesDict: Record<string, NodeDef>,
  edges: EdgeDef[],
): Record<string, { x: number; y: number }> {
  const ids = Object.keys(nodesDict);
  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();
  for (const id of ids) {
    incoming.set(id, []);
    outgoing.set(id, []);
  }
  for (const e of edges) {
    outgoing.get(e.from_node_id)?.push(e.to_node_id);
    incoming.get(e.to_node_id)?.push(e.from_node_id);
  }
  const layer = new Map<string, number>();
  const queue: string[] = ids.filter((id) => (incoming.get(id) ?? []).length === 0);
  for (const id of queue) layer.set(id, 0);
  while (queue.length) {
    const cur = queue.shift()!;
    const lvl = layer.get(cur) ?? 0;
    for (const next of outgoing.get(cur) ?? []) {
      const prev = layer.get(next);
      if (prev === undefined || prev < lvl + 1) {
        layer.set(next, lvl + 1);
        queue.push(next);
      }
    }
  }
  // any unplaced (cycles) → layer 0
  for (const id of ids) if (!layer.has(id)) layer.set(id, 0);
  const byLayer = new Map<number, string[]>();
  for (const id of ids) {
    const l = layer.get(id)!;
    if (!byLayer.has(l)) byLayer.set(l, []);
    byLayer.get(l)!.push(id);
  }
  const pos: Record<string, { x: number; y: number }> = {};
  const COL = 260;
  const ROW = 140;
  for (const [lvl, group] of byLayer) {
    group.forEach((id, i) => {
      pos[id] = { x: lvl * COL, y: i * ROW };
    });
  }
  return pos;
}
