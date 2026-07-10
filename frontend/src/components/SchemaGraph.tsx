import { useMemo } from "react";
import {
  Background,
  Controls,
  Handle,
  Position,
  ReactFlow,
  ReactFlowProvider,
  type Edge,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useSchemaStore } from "../store/useSchemaStore";
import { autoLayout } from "../store/useGraphStore";
import type { EdgeDef, NodeDef, SchemaCatalogField } from "../api/types";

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

function DependencyGraph() {
  const catalog = useSchemaStore((s) => s.catalog);
  const selectedId = useSchemaStore((s) => s.selectedId);
  const list = useSchemaStore((s) => s.list);
  const invalid = useSchemaStore((s) => s.invalid);
  const errorName = useSchemaStore((s) => s.errorName);
  const select = useSchemaStore((s) => s.select);

  const { nodes, edges } = useMemo(() => {
    if (!catalog) return { nodes: [] as Node[], edges: [] as Edge[] };
    const names = new Set(catalog.schemas.map((s) => s.name));
    // Persistently-broken schemas (from the endpoint) + the one whose last save
    // threw, if any — both drawn with a red border.
    const invalidSet = new Set(invalid);
    if (errorName) invalidSet.add(errorName);
    const selectedName = list.find((l) => l.id === selectedId)?.name ?? null;

    // Edge points dependency → dependent, so autoLayout puts base types on the
    // left and composites on the right. Dedupe (a schema may reference the same
    // type in several fields).
    const nodesDict: Record<string, NodeDef> = {};
    for (const s of catalog.schemas) nodesDict[s.name] = { id: s.name, type: "", config: {} };
    const defEdges: EdgeDef[] = [];
    const seen = new Set<string>();
    for (const s of catalog.schemas) {
      for (const f of s.fields) {
        const dep = baseType(f.type);
        if (!names.has(dep) || dep === s.name) continue;
        const key = `${dep}->${s.name}`;
        if (seen.has(key)) continue;
        seen.add(key);
        defEdges.push({ from_node_id: dep, from_slot: "", to_node_id: s.name, to_port: "" });
      }
    }

    const pos = autoLayout(nodesDict, defEdges);
    const rfNodes: Node[] = catalog.schemas.map((s) => ({
      id: s.name,
      type: "schema",
      position: pos[s.name] ?? { x: 0, y: 0 },
      data: {
        name: s.name,
        category: s.category,
        selected: s.name === selectedName,
        invalid: invalidSet.has(s.name),
        fields: s.fields,
      } satisfies SchemaNodeData,
    }));
    const rfEdges: Edge[] = defEdges.map((e) => ({
      id: `${e.from_node_id}->${e.to_node_id}`,
      source: e.from_node_id,
      target: e.to_node_id,
    }));
    return { nodes: rfNodes, edges: rfEdges };
  }, [catalog, selectedId, list, invalid, errorName]);

  if (!catalog) return <div className="muted small schema-graph-empty">Loading graph…</div>;
  if (catalog.schemas.length === 0)
    return <div className="muted small schema-graph-empty">No schemas to graph yet.</div>;

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      fitView
      nodesConnectable={false}
      elementsSelectable
      onNodeClick={(_e, n) => {
        // Clicking a user schema selects it for editing; dev schemas aren't editable.
        const row = list.find((l) => l.name === n.id);
        if (row) select(row.id);
      }}
    >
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
