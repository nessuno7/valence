import { create } from "zustand";
import {
  applyEdgeChanges,
  applyNodeChanges,
  MarkerType,
  type Edge,
  type EdgeChange,
  type Node,
  type NodeChange,
  type Connection,
  addEdge,
} from "@xyflow/react";
import type { AwaitingEntry, EdgeDef, GraphPayload, NodeDef, ResourceRef, RunPhaseBackend, SinkOutput } from "../api/types";
import { getSpec } from "../nodes/catalog";
import { layoutWithDagre } from "../lib/layout";
import type { PipelineNodeData } from "../nodes";

export type PipelineRFNode = Node<PipelineNodeData, "pipeline">;
export type PipelineRFEdge = Edge<{ from_slot: string; to_port: string }>;

// Arrowhead pointing at the target — cosmetic (helps read edge direction, esp.
// around loops). Shared by new (onConnect) and loaded (deserializeGraph) edges.
const EDGE_MARKER = { type: MarkerType.ArrowClosed, width: 18, height: 18 } as const;

export type RunPhase = "idle" | "running" | "completed" | "failed" | "paused" | "cancelled";

export type RunState = {
  workflowId: string | null;
  phase: RunPhase;
  message: string | null;
  completedTasks: number | null;
  pendingTasks: number | null;
  // Per-node id lists for canvas tinting. Empty arrays = no tint (white).
  pendingNodeIds: string[];
  completedNodeIds: string[];
  // User-input nodes currently blocking on the user: node_id -> the awaiting
  // envelope ({ incoming, node_type }). Key present = awaiting (grey + clickable).
  awaitingInput: Record<string, AwaitingEntry>;
  // For a failed run: the node id that raised (shown in the failure banner).
  failedNode: string | null;
  // For a completed run: sink node id → that sink's output (message string, or a
  // FileRef for cloud-output sinks). Shown under the status string. Null when not completed.
  result: Record<string, SinkOutput> | null;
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
  awaitingInput: {},
  failedNode: null,
  result: null,
  error: null,
};

type StoreState = {
  nodes: PipelineRFNode[];
  edges: PipelineRFEdge[];

  loadedGraphId: string | null;
  // Whether the canvas currently represents a runnable graph or a reusable subgraph.
  // Drives which endpoint Save targets and whether Run is offered.
  loadedKind: "graph" | "subgraph";
  graphName: string;
  selectedNodeId: string | null;

  // Graph-level bindings (alias -> ResourceRef). Today just an optional "store"
  // (kind "s3") binding the whole graph's file I/O to a saved object store; absent
  // ⇒ the backend injects the platform default store.
  graphResources: Record<string, ResourceRef>;

  // True when the in-memory graph has payload-affecting edits (nodes/edges/
  // config/name) that haven't been persisted via save. Pure view changes
  // (node moves, selection, port swap) do NOT set it.
  dirty: boolean;

  validationErrors: string[];
  warnings: string[];              // advisory, non-blocking findings from save/load
  apiError: string | null;
  // Bumped after the node catalog is refetched (e.g. a subgraph was created/
  // deleted) so catalog-driven views (Palette) re-render off the new module state.
  catalogVersion: number;

  run: RunState;

  // Which user-input node's form modal is open (null = closed).
  inputModalNodeId: string | null;

  // node/edge mutations
  onNodesChange: (changes: NodeChange<PipelineRFNode>[]) => void;
  onEdgesChange: (changes: EdgeChange<PipelineRFEdge>[]) => void;
  onConnect: (conn: Connection) => void;

  addNodeOfType: (nodeType: string, position: { x: number; y: number }) => void;
  setSelectedNode: (id: string | null) => void;
  // Deselect everything, syncing the React Flow `selected` flags too (so the
  // canvas re-renders, the same way clicking the empty pane does).
  clearSelection: () => void;
  updateNodeConfig: (nodeId: string, patch: Record<string, unknown>) => void;
  // Attach (ref) or detach (null) a binding on a node's declared slot `alias`.
  setNodeBinding: (nodeId: string, alias: string, ref: ResourceRef | null) => void;
  toggleNodePorts: (nodeId: string) => void;
  // Re-position every node with a dagre left-to-right auto-layout. View-only:
  // positions aren't part of the saved payload, so this never sets dirty.
  applyAutoLayout: () => void;

  // graph-level
  setGraphName: (name: string) => void;
  // Bind the whole graph's object store to a saved s3 credential (id), or null to
  // Generic graph-level binding setter for any alias/kind; null clears the entry
  // (→ the graph falls back to the platform default for that alias). One picker per
  // platform default (fetched from /resources/graph-defaults) drives this.
  setGraphBinding: (alias: string, kind: string, id: string | null) => void;
  // Replace the whole graph-level resource pool (used when loading a graph).
  setGraphResources: (resources: Record<string, ResourceRef>) => void;
  setLoadedGraph: (
    id: string,
    name: string,
    nodes: PipelineRFNode[],
    edges: PipelineRFEdge[],
    kind?: "graph" | "subgraph",
  ) => void;
  clearGraph: () => void;
  setDirty: (dirty: boolean) => void;
  setValidationErrors: (errors: string[]) => void;
  setWarnings: (warnings: string[]) => void;
  setApiError: (msg: string | null) => void;
  bumpCatalogVersion: () => void;

  // run state
  setRunStarted: (workflowId: string) => void;
  setRunStatus: (
    phase: RunPhaseBackend,
    message: string,
    completed: number,
    pending: number,
    pendingNodes: string[],
    completedNodes: string[],
    awaitingInput: Record<string, AwaitingEntry>,
    failedNode: string | null,
    result: Record<string, SinkOutput> | null,
  ) => void;
  setRunError: (msg: string) => void;
  resetRun: () => void;
  // Lock the run into a terminal "cancelled" display: gray phase, tints cleared.
  setRunCancelled: () => void;
  // Load a past run (from the history selector) as the active run, so its
  // status/tints/output populate from the next poll.
  selectRun: (workflowId: string) => void;

  // input modal
  openInputModal: (nodeId: string) => void;
  closeInputModal: () => void;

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
    case "cancelled":     return "cancelled";
    // Terminated/timed-out are surfaced to the user as a failed run.
    case "terminated":
    case "timed_out":     return "failed";
  }
}

export const useGraphStore = create<StoreState>((set, get) => ({
  nodes: [],
  edges: [],
  loadedGraphId: null,
  loadedKind: "graph",
  graphName: "",
  selectedNodeId: null,
  graphResources: {},
  dirty: false,
  validationErrors: [],
  warnings: [],
  apiError: null,
  catalogVersion: 0,
  run: initialRun,
  inputModalNodeId: null,

  // Node removals are payload-affecting → dirty. Position/selection/dimension
  // changes are view-only and must NOT flip dirty (or every drag would warn).
  onNodesChange: (changes) =>
    set((s) => ({
      nodes: applyNodeChanges(changes, s.nodes) as PipelineRFNode[],
      dirty: s.dirty || changes.some((c) => c.type === "remove"),
    })),

  onEdgesChange: (changes) =>
    set((s) => ({
      edges: applyEdgeChanges(changes, s.edges) as PipelineRFEdge[],
      dirty: s.dirty || changes.some((c) => c.type === "remove"),
    })),

  onConnect: (conn) => {
    if (!conn.sourceHandle || !conn.targetHandle) return; // backend requires named slot/port
    const edge: PipelineRFEdge = {
      id: `e_${conn.source}_${conn.sourceHandle}__${conn.target}_${conn.targetHandle}`,
      source: conn.source!,
      target: conn.target!,
      sourceHandle: conn.sourceHandle,
      targetHandle: conn.targetHandle,
      markerEnd: EDGE_MARKER,
      data: { from_slot: conn.sourceHandle, to_port: conn.targetHandle },
    };
    set((s) => ({ edges: addEdge(edge, s.edges) as PipelineRFEdge[], dirty: true }));
  },

  addNodeOfType: (nodeType, position) => {
    const spec = getSpec(nodeType);
    if (!spec) return;
    const id = nextNodeId(spec.category);
    const config: Record<string, unknown> = {};
    for (const f of spec.configFields) {
      if (f.default !== undefined) config[f.name] = f.default;
    }
    // Subgraph palette items carry the subgraph id; the backend selects the
    // referenced subgraph from config["subgraph_id"] (the type is the shared
    // "base_subgraph.{id}" string).
    if (spec.subgraph_id) config.subgraph_id = spec.subgraph_id;
    const newNode: PipelineRFNode = {
      id,
      type: "pipeline",
      position,
      data: { nodeType, config },
    };
    set((s) => ({ nodes: [...s.nodes, newNode], selectedNodeId: id, dirty: true }));
  },

  setSelectedNode: (id) => set({ selectedNodeId: id }),

  clearSelection: () =>
    set((s) => ({
      selectedNodeId: null,
      // New array reference (only for nodes that were selected) so React Flow
      // re-renders the canvas immediately instead of waiting for the next click.
      nodes: s.nodes.some((n) => n.selected)
        ? s.nodes.map((n) => (n.selected ? { ...n, selected: false } : n))
        : s.nodes,
    })),

  updateNodeConfig: (nodeId, patch) =>
    set((s) => ({
      nodes: s.nodes.map((n) =>
        n.id === nodeId
          ? { ...n, data: { ...n.data, config: { ...n.data.config, ...patch } } }
          : n,
      ),
      dirty: true,
    })),

  setNodeBinding: (nodeId, alias, ref) =>
    set((s) => ({
      nodes: s.nodes.map((n) => {
        if (n.id !== nodeId) return n;
        const bindings = { ...(n.data.bindings ?? {}) };
        if (ref === null) delete bindings[alias];
        else bindings[alias] = ref;
        return { ...n, data: { ...n.data, bindings } };
      }),
      dirty: true,
    })),

  // View-only: flips which side this node's handles render on so feedback
  // edges (e.g. around a loop) don't cross. Not serialized → not dirty.
  toggleNodePorts: (nodeId) =>
    set((s) => ({
      nodes: s.nodes.map((n) =>
        n.id === nodeId
          ? { ...n, data: { ...n.data, portsSwapped: !n.data.portsSwapped } }
          : n,
      ),
    })),

  applyAutoLayout: () =>
    set((s) => ({ nodes: layoutWithDagre(s.nodes, s.edges, "LR") })),

  setGraphName: (name) => set({ graphName: name, dirty: true }),

  setGraphBinding: (alias, kind, id) =>
    set((s) => {
      const graphResources = { ...s.graphResources };
      if (id === null) delete graphResources[alias];
      else graphResources[alias] = { kind, alias, id };
      return { graphResources, dirty: true };
    }),

  setGraphResources: (resources) => set({ graphResources: resources }),

  setLoadedGraph: (id, name, nodes, edges, kind = "graph") =>
    set({
      loadedGraphId: id,
      loadedKind: kind,
      graphName: name,
      nodes,
      edges,
      selectedNodeId: null,
      dirty: false,
      validationErrors: [],
      warnings: [],
      apiError: null,
      run: initialRun,
    }),

  clearGraph: () =>
    set({
      nodes: [],
      edges: [],
      loadedGraphId: null,
      loadedKind: "graph",
      graphName: "",
      selectedNodeId: null,
      graphResources: {},
      dirty: false,
      validationErrors: [],
      warnings: [],
      apiError: null,
      run: initialRun,
    }),

  setDirty: (dirty) => set({ dirty }),
  setValidationErrors: (errors) => set({ validationErrors: errors }),
  setWarnings: (warnings) => set({ warnings }),
  setApiError: (msg) => set({ apiError: msg }),
  bumpCatalogVersion: () => set((s) => ({ catalogVersion: s.catalogVersion + 1 })),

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
        awaitingInput: {},
        failedNode: null,
        result: null,
        error: null,
      },
    }),

  setRunStatus: (phase, message, completed, pending, pendingNodes, completedNodes, awaitingInput, failedNode, result) =>
    set((s) => {
      // Once a terminal phase is locked in locally (cancelled/completed/failed),
      // ignore late in-flight polls that would otherwise resurrect "running".
      if (s.run.phase === "cancelled" || s.run.phase === "completed" || s.run.phase === "failed") {
        return {};
      }
      return {
        run: {
          ...s.run,
          phase: mapPhase(phase),
          message,
          completedTasks: completed,
          pendingTasks: pending,
          pendingNodeIds: pendingNodes,
          completedNodeIds: completedNodes,
          awaitingInput,
          failedNode,
          result,
          error: null,
        },
        // Auto-close the modal if its node stopped asking (input accepted / run ended).
        inputModalNodeId:
          s.inputModalNodeId && s.inputModalNodeId in awaitingInput
            ? s.inputModalNodeId
            : null,
      };
    }),

  setRunError: (msg) =>
    set((s) => ({ run: { ...s.run, error: msg } })),

  resetRun: () => set({ run: initialRun, inputModalNodeId: null }),

  // Cancel/Terminate landed: show a gray "cancelled" phase and drop all node
  // tints. workflowId is kept so the panel keeps context; the poll's terminal
  // guard stops further polling.
  setRunCancelled: () =>
    set((s) => ({
      run: {
        ...s.run,
        phase: "cancelled",
        message: "CANCELLED",
        pendingNodeIds: [],
        completedNodeIds: [],
        awaitingInput: {},
        failedNode: null,
        result: null,
        error: null,
      },
      inputModalNodeId: null,
    })),

  // Adopt a past run as the active one. Phase is set to "running" so the poll
  // effect in RunControls fires once and fetches its status — for a finished
  // run that's the DB-cached terminal payload (phase/result/failed_node), which
  // then locks in via setRunStatus' terminal guard; a still-live run keeps polling.
  selectRun: (workflowId) =>
    set({
      run: { ...initialRun, workflowId, phase: "running", message: "loading…" },
      inputModalNodeId: null,
    }),

  openInputModal: (nodeId) => set({ inputModalNodeId: nodeId }),
  closeInputModal: () => set({ inputModalNodeId: null }),

  toPayload: () => {
    const { nodes, edges, graphName, graphResources } = get();
    const nodeDict: Record<string, NodeDef> = {};
    for (const n of nodes) {
      nodeDict[n.id] = {
        id: n.id,
        type: n.data.nodeType,
        config: n.data.config ?? {},
        // Only emit bindings when present, so nodes that take none stay clean.
        ...(n.data.bindings && Object.keys(n.data.bindings).length > 0
          ? { bindings: n.data.bindings }
          : {}),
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
    return { name: graphName, nodes: nodeDict, edges: edgeList, resources: graphResources };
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
    data: {
      nodeType: n.type,
      config: (n.config ?? {}) as Record<string, unknown>,
      bindings: n.bindings ?? {},
    },
  }));
  const rfEdges: PipelineRFEdge[] = edges.map((e) => ({
    id: `e_${e.from_node_id}_${e.from_slot}__${e.to_node_id}_${e.to_port}`,
    source: e.from_node_id,
    target: e.to_node_id,
    sourceHandle: e.from_slot,
    targetHandle: e.to_port,
    markerEnd: EDGE_MARKER,
    data: { from_slot: e.from_slot, to_port: e.to_port },
  }));
  return { nodes: rfNodes, edges: rfEdges };
}

// Longest-path layering. Handles cyclic graphs by detecting back-edges via
// iterative DFS and ignoring them during layering — otherwise each pass
// around a cycle would bump layer values unbounded, producing nodes at
// x ≈ 13000px ("infinitely long edge" artifact).
export function autoLayout(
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

  // ── identify back-edges (iterative DFS, no recursion stack risk) ──
  const visited = new Set<string>();
  const onStack = new Set<string>();
  const backEdges = new Set<string>();   // "from->to" keys
  for (const start of ids) {
    if (visited.has(start)) continue;
    const stack: { node: string; idx: number }[] = [{ node: start, idx: 0 }];
    visited.add(start);
    onStack.add(start);
    while (stack.length) {
      const top = stack[stack.length - 1];
      const children = outgoing.get(top.node) ?? [];
      if (top.idx >= children.length) {
        onStack.delete(top.node);
        stack.pop();
        continue;
      }
      const next = children[top.idx++];
      if (!visited.has(next)) {
        visited.add(next);
        onStack.add(next);
        stack.push({ node: next, idx: 0 });
      } else if (onStack.has(next)) {
        backEdges.add(`${top.node}->${next}`);
      }
    }
  }

  // ── longest-path layering (back-edges ignored, so DAG semantics apply) ──
  const isFwdInEmpty = (id: string) =>
    (incoming.get(id) ?? []).every((from) => backEdges.has(`${from}->${id}`));
  const layer = new Map<string, number>();
  for (const id of ids) if (isFwdInEmpty(id)) layer.set(id, 0);

  // Bellman-Ford-style relaxation, at most N iterations (longest DAG path = N).
  for (let i = 0; i < ids.length; i++) {
    let changed = false;
    for (const id of ids) {
      const cur = layer.get(id);
      if (cur === undefined) continue;
      for (const next of outgoing.get(id) ?? []) {
        if (backEdges.has(`${id}->${next}`)) continue;
        const prev = layer.get(next);
        if (prev === undefined || prev < cur + 1) {
          layer.set(next, cur + 1);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }
  // any unplaced (e.g. isolated subgraph entirely within a cycle) → layer 0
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
