import { useCallback, useEffect, useRef, useState } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
  Panel,
  Position,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useSchemaStore } from "../store/useSchemaStore";
import { layoutWithDagre } from "../lib/layout";
import { schemaReferences, schemasWithCollection } from "../lib/schemaTypes";
import type { SchemaCatalog, SchemaCatalogField, SchemaListItem } from "../api/types";

// Fallback node size (mirrors layout.ts) for packing math before React Flow has
// measured a node's DOM.
const FALLBACK = { width: 180, height: 60 };
const nodeSize = (n: Node) => ({
  w: n.measured?.width ?? n.width ?? FALLBACK.width,
  h: n.measured?.height ?? n.height ?? FALLBACK.height,
});

const CHIP_ID = "__standalone_chip__";
const MISSING_PREFIX = "missing:";

type GraphMode = "focus" | "global";

type SchemaNodeData = {
  name: string;
  category: string;
  selected: boolean;
  invalid: boolean;
  missing: boolean;
  fields: SchemaCatalogField[];
};

// Custom node: the schema name, plus a hover tooltip listing its fields. A
// `missing` node is a phantom for a referenced type that doesn't exist — it
// mirrors the "references unknown type" error from the edit panel (red, dashed).
function SchemaGraphNode({ data }: NodeProps) {
  const d = data as unknown as SchemaNodeData;
  const dev = d.category === "developer";
  return (
    <div
      className={`sg-node${dev ? " dev" : ""}${d.invalid ? " invalid" : ""}${
        d.missing ? " missing" : ""
      }${d.selected ? " selected" : ""}`}
    >
      <Handle type="target" position={Position.Left} />
      <span className="sg-node-name">
        {d.name}
        {dev ? " ⚙" : ""}
      </span>
      <div className="node-tooltip">
        {d.missing ? (
          <span className="port-tooltip-empty">references unknown type</span>
        ) : (
          <>
            <div className="node-tooltip-heading">Fields</div>
            {d.fields.length === 0 ? (
              <span className="port-tooltip-empty">(no fields)</span>
            ) : (
              <ul className="port-tooltip-list">
                {d.fields.map((f) => (
                  <li key={f.name}>
                    {f.name}: <code>{f.type}</code>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

// Collapsed representation of every schema that has no dependency at all.
function StandaloneChipNode({ data }: NodeProps) {
  const count = (data as { count: number }).count;
  return (
    <div className="sg-chip">
      {count} standalone schema{count === 1 ? "" : "s"}
    </div>
  );
}

// Module-level so React Flow doesn't warn about a new nodeTypes object per render.
const nodeTypes = { schema: SchemaGraphNode, standaloneChip: StandaloneChipNode };

function edgeMarker(missing: boolean) {
  const marker = {
    markerEnd: {
      type: MarkerType.ArrowClosed,
      width: 18,
      height: 18,
      ...(missing ? { color: "#dc2626" } : {}),
    },
  };
  return missing
    ? { ...marker, style: { stroke: "#dc2626", strokeDasharray: "6 4" } }
    : marker;
}

// Full topology from the catalog: every schema node + a phantom node per missing
// referenced type, the dependency/missing edges, and an undirected adjacency map
// used to find connected components. Real edges point dependency → dependent
// (base types on the left); missing edges point schema → the unknown type it
// references (matching the edit-panel error's direction).
function buildTopology(
  catalog: SchemaCatalog,
  list: SchemaListItem[],
  selectedId: string | null,
  invalidSet: Set<string>,
  measured: Map<string, Node["measured"]>,
): {
  nodes: Node[];
  edges: Edge[];
  adjacency: Map<string, Set<string>>;
  deps: Map<string, Set<string>>;
} {
  // Collection is a container but also a real schema, so it graphs as a node.
  const schemas = schemasWithCollection(catalog);
  const names = new Set(schemas.map((s) => s.name));
  // Primitive types (scalars) reported by the backend catalog — never references.
  const scalars = new Set(catalog.scalars);
  const selectedName = list.find((l) => l.id === selectedId)?.name ?? null;

  const edges: Edge[] = [];
  const adjacency = new Map<string, Set<string>>();
  // Directed "X depends on Y" (schema → the schema/missing type it references),
  // used to focus a node's ancestors (dependencies) only.
  const deps = new Map<string, Set<string>>();
  const missingTypes = new Set<string>();
  const seen = new Set<string>();
  const link = (a: string, b: string) => {
    (adjacency.get(a) ?? adjacency.set(a, new Set()).get(a)!).add(b);
    (adjacency.get(b) ?? adjacency.set(b, new Set()).get(b)!).add(a);
  };
  const dependsOn = (a: string, b: string) =>
    (deps.get(a) ?? deps.set(a, new Set()).get(a)!).add(b);

  // Draw a dependency edge dep → s (dep on the left). Registered deps link node to
  // node; an unknown name spawns a red phantom, matching the edit-panel error.
  const addDep = (s: string, dep: string) => {
    if (dep === s) return; // a schema referencing itself draws no edge
    if (names.has(dep)) {
      dependsOn(s, dep);
      const key = `${dep}->${s}`;
      if (seen.has(key)) return;
      seen.add(key);
      edges.push({ id: key, source: dep, target: s, ...edgeMarker(false) });
      link(dep, s);
    } else {
      const missId = `${MISSING_PREFIX}${dep}`;
      dependsOn(s, missId);
      const key = `miss:${s}->${dep}`;
      if (seen.has(key)) return;
      seen.add(key);
      edges.push({ id: key, source: s, target: missId, ...edgeMarker(true) });
      missingTypes.add(dep);
      link(s, missId);
    }
  };

  for (const s of schemas) {
    // A field contributes an edge per schema it references at ANY generic level
    // (Collection[IntBox] → both Collection and IntBox); scalars/enums add none.
    for (const f of s.fields) {
      for (const dep of schemaReferences(f.type, names, scalars)) addDep(s.name, dep);
    }
    // An alias schema IS its generic (FolderRef = Collection[FileRef]): draw the
    // is-a edges its flattened `fields` can't express (→ Collection, → FileRef).
    if (s.alias) {
      for (const dep of schemaReferences(s.alias, names, scalars)) addDep(s.name, dep);
    }
  }

  const mk = (id: string, data: SchemaNodeData): Node => ({
    id,
    type: "schema",
    position: { x: 0, y: 0 },
    data: data as unknown as Record<string, unknown>,
    measured: measured.get(id),
  });

  const nodes: Node[] = schemas.map((s) =>
    mk(s.name, {
      name: s.name,
      category: s.category,
      selected: s.name === selectedName,
      invalid: invalidSet.has(s.name),
      missing: false,
      fields: s.fields,
    }),
  );
  for (const dep of missingTypes) {
    nodes.push(
      mk(`${MISSING_PREFIX}${dep}`, {
        name: dep,
        category: "",
        selected: false,
        invalid: false,
        missing: true,
        fields: [],
      }),
    );
  }

  return { nodes, edges, adjacency, deps };
}

// Weakly-connected components over the undirected adjacency (iterative DFS).
function connectedComponents(
  nodeIds: string[],
  adjacency: Map<string, Set<string>>,
): string[][] {
  const seen = new Set<string>();
  const comps: string[][] = [];
  for (const start of nodeIds) {
    if (seen.has(start)) continue;
    const comp: string[] = [];
    const stack = [start];
    seen.add(start);
    while (stack.length) {
      const id = stack.pop()!;
      comp.push(id);
      for (const nb of adjacency.get(id) ?? []) {
        if (!seen.has(nb)) {
          seen.add(nb);
          stack.push(nb);
        }
      }
    }
    comps.push(comp);
  }
  return comps;
}

// Lay out one component with dagre, then shift it to the origin and report its
// bounding box so the caller can pack it into the grid.
function layoutCluster(
  ids: Set<string>,
  nodes: Node[],
  edges: Edge[],
): { nodes: Node[]; width: number; height: number } {
  const laid = layoutWithDagre(
    nodes.filter((n) => ids.has(n.id)),
    edges.filter((e) => ids.has(e.source) && ids.has(e.target)),
    "LR",
  );
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity;
  for (const n of laid) {
    const { w, h } = nodeSize(n);
    minX = Math.min(minX, n.position.x);
    minY = Math.min(minY, n.position.y);
    maxX = Math.max(maxX, n.position.x + w);
    maxY = Math.max(maxY, n.position.y + h);
  }
  return {
    nodes: laid.map((n) => ({ ...n, position: { x: n.position.x - minX, y: n.position.y - minY } })),
    width: maxX - minX,
    height: maxY - minY,
  };
}

// Focus view: the selected schema plus its ancestors only — every schema it
// depends on, transitively, and any missing types it references. Dependents
// (schemas that consume it) are intentionally left out. Empty when nothing is
// selected — the list already covers everything else.
function buildFocus(
  topo: ReturnType<typeof buildTopology>,
  selectedName: string | null,
): { nodes: Node[]; edges: Edge[] } {
  if (!selectedName) return { nodes: [], edges: [] };
  const ids = new Set<string>([selectedName]);
  const stack = [selectedName];
  while (stack.length) {
    const cur = stack.pop()!;
    for (const dep of topo.deps.get(cur) ?? []) {
      if (!ids.has(dep)) {
        ids.add(dep);
        stack.push(dep);
      }
    }
  }
  const edges = topo.edges.filter((e) => ids.has(e.source) && ids.has(e.target));
  return { nodes: layoutWithDagre(topo.nodes.filter((n) => ids.has(n.id)), edges, "LR"), edges };
}

// Global map: dagre each weakly-connected component on its own, shelf-pack the
// clusters into a rough grid, and collapse every edgeless schema into one chip
// (so orphans don't stack into a sparse column the way a single dagre pass does).
function buildGlobal(topo: ReturnType<typeof buildTopology>): { nodes: Node[]; edges: Edge[] } {
  const comps = connectedComponents(
    topo.nodes.map((n) => n.id),
    topo.adjacency,
  );

  const cells: { nodes: Node[]; width: number; height: number }[] = [];
  let standaloneCount = 0;
  for (const comp of comps) {
    if (comp.length === 1) {
      standaloneCount += 1; // phantoms always have an edge, so this is a real orphan schema
      continue;
    }
    cells.push(layoutCluster(new Set(comp), topo.nodes, topo.edges));
  }
  if (standaloneCount > 0) {
    cells.push({
      nodes: [
        {
          id: CHIP_ID,
          type: "standaloneChip",
          position: { x: 0, y: 0 },
          width: 220,
          height: 48,
          data: { count: standaloneCount },
        },
      ],
      width: 220,
      height: 48,
    });
  }

  // Shelf-pack: rows wrap once they pass a roughly-square target width. Tallest
  // clusters first keeps the shelves tight.
  cells.sort((a, b) => b.height - a.height);
  const gap = 60;
  const area = cells.reduce((s, c) => s + c.width * c.height, 0);
  const maxW = cells.reduce((m, c) => Math.max(m, c.width), 0);
  const rowLimit = Math.max(maxW, Math.sqrt(area) * 1.4);

  const placed: Node[] = [];
  let x = 0,
    y = 0,
    rowH = 0;
  for (const cell of cells) {
    if (x > 0 && x + cell.width > rowLimit) {
      x = 0;
      y += rowH + gap;
      rowH = 0;
    }
    for (const n of cell.nodes) {
      placed.push({ ...n, position: { x: n.position.x + x, y: n.position.y + y } });
    }
    x += cell.width + gap;
    rowH = Math.max(rowH, cell.height);
  }

  // Every edge connects two clustered (non-standalone) nodes, so all survive.
  return { nodes: placed, edges: topo.edges };
}

function buildGraph(
  catalog: SchemaCatalog,
  list: SchemaListItem[],
  selectedId: string | null,
  invalid: string[],
  errorName: string | null,
  mode: GraphMode,
  measured: Map<string, Node["measured"]>,
): { nodes: Node[]; edges: Edge[] } {
  const invalidSet = new Set(invalid);
  if (errorName) invalidSet.add(errorName);
  const topo = buildTopology(catalog, list, selectedId, invalidSet, measured);
  if (mode === "focus") {
    return buildFocus(topo, list.find((l) => l.id === selectedId)?.name ?? null);
  }
  return buildGlobal(topo);
}

function DependencyGraph() {
  const catalog = useSchemaStore((s) => s.catalog);
  const selectedId = useSchemaStore((s) => s.selectedId);
  const list = useSchemaStore((s) => s.list);
  const invalid = useSchemaStore((s) => s.invalid);
  const errorName = useSchemaStore((s) => s.errorName);
  const select = useSchemaStore((s) => s.select);

  const [mode, setMode] = useState<GraphMode>("focus");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const { fitView, setCenter, getZoom } = useReactFlow();

  // Live nodes, read synchronously so a rebuild can reuse measured sizes and
  // preserve positions without listing `nodes` as an effect dependency.
  const nodesRef = useRef<Node[]>(nodes);
  nodesRef.current = nodes;
  const prevSigRef = useRef("");
  const prevSelRef = useRef<string | null>(null);

  // Pan so the selected schema sits in the middle of the view (focus mode). In
  // global mode, or with nothing selected, fall back to framing the whole graph.
  // Keeps the current zoom so repeated selections just glide, they don't rescale.
  const frame = useCallback(
    (rendered: Node[], selectedName: string | null) => {
      const target = mode === "focus" && selectedName
        ? rendered.find((n) => n.id === selectedName)
        : null;
      window.requestAnimationFrame(() => {
        if (target) {
          const { w, h } = nodeSize(target);
          void setCenter(target.position.x + w / 2, target.position.y + h / 2, {
            zoom: getZoom(),
            duration: 300,
          });
        } else if (rendered.length) {
          void fitView({ duration: 300 });
        }
      });
    },
    [mode, setCenter, getZoom, fitView],
  );

  // Rebuild on any data/mode change. Re-frame when the rendered node set changes
  // (new connected component) OR the selection moves — the latter re-centers on a
  // sibling in the same component. A pure restyle (invalid flag toggling) keeps
  // positions, manual drags, and the current viewport in place.
  useEffect(() => {
    if (!catalog) {
      setNodes([]);
      setEdges([]);
      prevSigRef.current = "";
      prevSelRef.current = null;
      return;
    }
    const measured = new Map(nodesRef.current.map((n) => [n.id, n.measured]));
    const built = buildGraph(catalog, list, selectedId, Object.keys(invalid), errorName, mode, measured);
    const sig = `${mode}::${built.nodes.map((n) => n.id).sort().join(",")}`;
    const structural = sig !== prevSigRef.current;
    const selectionChanged = selectedId !== prevSelRef.current;
    prevSigRef.current = sig;
    prevSelRef.current = selectedId;

    let rendered = built.nodes;
    if (!structural) {
      const pos = new Map(nodesRef.current.map((n) => [n.id, n.position]));
      rendered = built.nodes.map((n) => (pos.has(n.id) ? { ...n, position: pos.get(n.id)! } : n));
    }
    setNodes(rendered);
    setEdges(built.edges);

    if (structural || selectionChanged) {
      frame(rendered, list.find((l) => l.id === selectedId)?.name ?? null);
    }
  }, [catalog, list, selectedId, invalid, errorName, mode, setNodes, setEdges, frame]);

  // Re-run the layout for the current mode using the nodes' measured sizes, then
  // frame the result.
  const onLayout = useCallback(() => {
    if (!catalog) return;
    const measured = new Map(nodesRef.current.map((n) => [n.id, n.measured]));
    const built = buildGraph(catalog, list, selectedId, Object.keys(invalid), errorName, mode, measured);
    setNodes(built.nodes);
    setEdges(built.edges);
    window.requestAnimationFrame(() => void fitView({ duration: 300 }));
  }, [catalog, list, selectedId, invalid, errorName, mode, setNodes, setEdges, fitView]);

  if (!catalog) return <div className="muted small schema-graph-empty">Loading graph…</div>;
  if (catalog.schemas.length === 0)
    return <div className="muted small schema-graph-empty">No schemas to graph yet.</div>;

  const focusEmpty = mode === "focus" && nodes.length === 0;

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      nodeTypes={nodeTypes}
      fitView
      nodesConnectable={false}
      onNodeClick={(_e, n) => {
        if (n.type !== "schema") return; // ignore the standalone chip
        // Only user schemas are editable/selectable (phantom + dev nodes aren't).
        const row = list.find((l) => l.name === n.id);
        if (!row) return;
        select(row.id);
        if (mode === "global") setMode("focus");
      }}
    >
      <Panel position="top-right">
        <div className="sg-toolbar">
          <button
            className="sg-layout-btn"
            onClick={() => setMode((m) => (m === "focus" ? "global" : "focus"))}
            title={
              mode === "focus"
                ? "Show every schema, clustered"
                : "Focus the selected schema's dependencies"
            }
          >
            {mode === "focus" ? "Global map ⊞" : "Focus ◎"}
          </button>
          <button className="sg-layout-btn" onClick={onLayout} title="Arrange (dagre)">
            Auto-layout ↦
          </button>
        </div>
      </Panel>
      {focusEmpty && (
        <div className="sg-graph-hint">
          Select a schema to focus its dependencies, or switch to Global map.
        </div>
      )}
      <Background />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}

// Own provider so this flow's store never collides with the graph builder's.
export default function SchemaGraph() {
  return (
    <ReactFlowProvider>
      <DependencyGraph />
    </ReactFlowProvider>
  );
}
