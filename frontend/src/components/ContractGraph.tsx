import { useEffect, useMemo } from "react";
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
import { useContractStore } from "../store/useContractStore";
import { layoutWithDagre } from "../lib/layout";
import type { SchemaCatalog, SchemaCatalogField } from "../api/types";

// Role → colour. A schema used in several roles gets one ring per role (no
// blended fill), so the roles stay individually legible.
const ROLE_COLORS = { in: "#3b82f6", out: "#22c55e", cfg: "#f59e0b" } as const;
type Role = keyof typeof ROLE_COLORS;
const ROLE_ORDER: Role[] = ["in", "out", "cfg"];
const ROLE_LABEL: Record<Role, string> = { in: "input", out: "output", cfg: "config" };

// Strip container wrappers ("Collection[FileRef]" → "FileRef") to the base schema
// name — graph nodes are keyed by base schema name.
function baseType(display: string): string {
  let t = display.trim();
  let m: RegExpMatchArray | null;
  while ((m = t.match(/^\w+\[(.*)\]$/))) t = m[1].trim();
  return t;
}

type ContractNodeData = {
  name: string;
  dev: boolean;
  invalid: boolean;
  roles: Role[];
  fields: SchemaCatalogField[];
};

// Same node as the schema dependency graph (white/dev/invalid + a hover preview
// of its fields). The ONLY addition: one coloured ring per role the current
// contract uses this schema in — concentric so multiple roles never blend.
function ContractGraphNode({ data }: NodeProps) {
  const d = data as unknown as ContractNodeData;
  const ring = d.roles.length
    ? d.roles.map((r, i) => `0 0 0 ${2 * (i + 1)}px ${ROLE_COLORS[r]}`).join(", ") +
      ", 0 1px 2px rgba(0,0,0,0.08)"
    : undefined;
  const roleText = d.roles.map((r) => ROLE_LABEL[r]).join(" + ");
  return (
    <div
      className={`sg-node${d.dev ? " dev" : ""}${d.invalid ? " invalid" : ""}`}
      style={ring ? { boxShadow: ring } : undefined}
      title={roleText ? `used as ${roleText}` : undefined}
    >
      <Handle type="target" position={Position.Left} />
      <span className="sg-node-name">
        {d.name}
        {d.dev ? " ⚙" : ""}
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

const nodeTypes = { schema: ContractGraphNode };

// Full schema dependency graph (all dev+user schemas + field-dependency edges),
// with role rings from the current contract and broken schemas flagged red.
function buildGraph(
  catalog: SchemaCatalog,
  roleMap: Map<string, Role[]>,
  invalid: string[],
): { nodes: Node[]; edges: Edge[] } {
  const names = new Set(catalog.schemas.map((s) => s.name));
  const invalidSet = new Set(invalid);
  const edges: Edge[] = [];
  const seen = new Set<string>();
  for (const s of catalog.schemas) {
    for (const f of s.fields) {
      const dep = baseType(f.type);
      if (!names.has(dep) || dep === s.name) continue;
      const key = `${dep}->${s.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      edges.push({ id: key, source: dep, target: s.name, markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 } });
    }
  }
  const nodes: Node[] = catalog.schemas.map((s) => ({
    id: s.name,
    type: "schema",
    position: { x: 0, y: 0 },
    data: {
      name: s.name,
      dev: s.category === "developer",
      invalid: invalidSet.has(s.name),
      roles: (roleMap.get(s.name) ?? []).slice().sort((a, b) => ROLE_ORDER.indexOf(a) - ROLE_ORDER.indexOf(b)),
      fields: s.fields,
    } satisfies ContractNodeData,
  }));
  return { nodes: layoutWithDagre(nodes, edges, "LR"), edges };
}

function DependencyGraph() {
  const catalog = useContractStore((s) => s.schemaCatalog);
  const draft = useContractStore((s) => s.draft);
  const invalidSchemas = useContractStore((s) => s.invalidSchemas);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const { fitView } = useReactFlow();

  // Which role(s) the current draft uses each schema in (keyed by base name).
  const roleMap = useMemo(() => {
    const m = new Map<string, Set<Role>>();
    const add = (schema: string, role: Role) => {
      if (!schema) return;
      const n = baseType(schema);
      if (!m.has(n)) m.set(n, new Set());
      m.get(n)!.add(role);
    };
    draft.inputs.forEach((r) => add(r.schema, "in"));
    draft.outputs.forEach((r) => add(r.schema, "out"));
    if (draft.config) add(draft.config, "cfg");
    return new Map([...m].map(([k, v]) => [k, [...v]] as [string, Role[]]));
  }, [draft]);

  // Rebuild on catalog/role/validity change, preserving node positions so
  // re-tinting never shifts the layout (same approach as the schema graph).
  useEffect(() => {
    if (!catalog) {
      setNodes([]);
      setEdges([]);
      return;
    }
    const built = buildGraph(catalog, roleMap, invalidSchemas);
    setNodes((prev) => {
      const pos = new Map(prev.map((n) => [n.id, n.position]));
      return built.nodes.map((n) => (pos.has(n.id) ? { ...n, position: pos.get(n.id)! } : n));
    });
    setEdges(built.edges);
  }, [catalog, roleMap, invalidSchemas, setNodes, setEdges]);

  const onLayout = () => {
    setNodes((nds) => layoutWithDagre(nds, edges, "LR"));
    window.requestAnimationFrame(() => void fitView({ duration: 300 }));
  };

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
    >
      <Panel position="top-left">
        <div className="contract-legend">
          {ROLE_ORDER.map((r) => (
            <span key={r} className="contract-legend-item">
              <span className="contract-legend-swatch" style={{ background: ROLE_COLORS[r] }} />
              {ROLE_LABEL[r]}
            </span>
          ))}
        </div>
      </Panel>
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

export default function ContractGraph() {
  return (
    <ReactFlowProvider>
      <DependencyGraph />
    </ReactFlowProvider>
  );
}
