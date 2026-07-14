import { useCallback, useEffect } from "react";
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
import type { SchemaCatalog, SchemaCatalogField, SchemaListItem } from "../api/types";

// Strip container wrappers ("list[IntBox]" → "IntBox") down to the base type name
// so we can tell whether a field references another schema.
function baseType(display: string): string {
  let t = display.trim();
  let m: RegExpMatchArray | null;
  while ((m = t.match(/^\w+\[(.*)\]$/))) t = m[1].trim();
  return t;
}

type SchemaNodeData = {
  name: string;
  category: string;
  selected: boolean;
  invalid: boolean;
  fields: SchemaCatalogField[];
};

// Custom node: the schema name, plus a hover tooltip listing its fields and their
// rendered type strings (same dark-pill style as the graph builder's node tooltip).
function SchemaGraphNode({ data }: NodeProps) {
  const d = data as unknown as SchemaNodeData;
  const dev = d.category === "developer";
  return (
    <div
      className={`sg-node${dev ? " dev" : ""}${d.invalid ? " invalid" : ""}${
        d.selected ? " selected" : ""
      }`}
    >
      <Handle type="target" position={Position.Left} />
      <span className="sg-node-name">
        {d.name}
        {dev ? " ⚙" : ""}
      </span>
      <div className="node-tooltip">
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
      </div>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

// Module-level so React Flow doesn't warn about a new nodeTypes object per render.
const nodeTypes = { schema: SchemaGraphNode };

// Build the graph (nodes + dependency edges) from the catalog, laid out LR with
// dagre for the initial positions. Edge points dependency → dependent, so base
// types sit on the left and composites on the right.
function buildGraph(
  catalog: SchemaCatalog,
  list: SchemaListItem[],
  selectedId: string | null,
  invalid: string[],
  errorName: string | null,
): { nodes: Node[]; edges: Edge[] } {
  const names = new Set(catalog.schemas.map((s) => s.name));
  const invalidSet = new Set(invalid);
  if (errorName) invalidSet.add(errorName);
  const selectedName = list.find((l) => l.id === selectedId)?.name ?? null;

  const edges: Edge[] = [];
  const seen = new Set<string>();
  for (const s of catalog.schemas) {
    for (const f of s.fields) {
      const dep = baseType(f.type);
      if (!names.has(dep) || dep === s.name) continue;
      const key = `${dep}->${s.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({
        id: key,
        source: dep,
        target: s.name,
        // Arrowhead points at the dependent, so a cycle (A→B→A) reads clearly.
        markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 },
      });
    }
  }

  const nodes: Node[] = catalog.schemas.map((s) => ({
    id: s.name,
    type: "schema",
    position: { x: 0, y: 0 },
    data: {
      name: s.name,
      category: s.category,
      selected: s.name === selectedName,
      invalid: invalidSet.has(s.name),
      fields: s.fields,
    } satisfies SchemaNodeData,
  }));

  return { nodes: layoutWithDagre(nodes, edges, "LR"), edges };
}

function DependencyGraph() {
  const catalog = useSchemaStore((s) => s.catalog);
  const selectedId = useSchemaStore((s) => s.selectedId);
  const list = useSchemaStore((s) => s.list);
  const invalid = useSchemaStore((s) => s.invalid);
  const errorName = useSchemaStore((s) => s.errorName);
  const select = useSchemaStore((s) => s.select);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const { fitView } = useReactFlow();

  // Rebuild when the data changes, but PRESERVE existing node positions — so
  // selecting/flagging a schema restyles without moving anything, and manual
  // drags or a prior Auto-layout survive. New nodes get dagre's initial position.
  useEffect(() => {
    if (!catalog) {
      setNodes([]);
      setEdges([]);
      return;
    }
    const built = buildGraph(catalog, list, selectedId, Object.keys(invalid), errorName);
    setNodes((prev) => {
      const pos = new Map(prev.map((n) => [n.id, n.position]));
      return built.nodes.map((n) => (pos.has(n.id) ? { ...n, position: pos.get(n.id)! } : n));
    });
    setEdges(built.edges);
  }, [catalog, list, selectedId, invalid, errorName, setNodes, setEdges]);

  // Re-run dagre using the nodes' measured sizes, then frame the result.
  const onLayout = useCallback(() => {
    setNodes((nds) => layoutWithDagre(nds, edges, "LR"));
    window.requestAnimationFrame(() => void fitView({ duration: 300 }));
  }, [edges, setNodes, fitView]);

  if (!catalog) return <div className="muted small schema-graph-empty">Loading graph…</div>;
  if (catalog.schemas.length === 0)
    return <div className="muted small schema-graph-empty">No schemas to graph yet.</div>;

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
        // Clicking a user schema selects it for editing; dev schemas aren't editable.
        const row = list.find((l) => l.name === n.id);
        if (row) select(row.id);
      }}
    >
      <Panel position="top-right">
        <button className="sg-layout-btn" onClick={onLayout} title="Arrange left-to-right (dagre)">
          Auto-layout ↦
        </button>
      </Panel>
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
