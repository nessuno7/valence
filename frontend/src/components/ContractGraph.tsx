import { useEffect, useMemo, useRef } from "react";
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
import { baseType, schemasWithCollection } from "../lib/schemaTypes";
import type { SchemaCatalog, SchemaCatalogField } from "../api/types";

// Role → colour. A schema used in several roles gets one ring per role (no
// blended fill), so the roles stay individually legible.
const ROLE_COLORS = { in: "#3b82f6", out: "#22c55e", cfg: "#f59e0b" } as const;
type Role = keyof typeof ROLE_COLORS;
const ROLE_ORDER: Role[] = ["in", "out", "cfg"];
const ROLE_LABEL: Record<Role, string> = { in: "input", out: "output", cfg: "config" };

type ContractNodeData = {
  name: string;
  dev: boolean;
  invalid: boolean;
  missing: boolean;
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
      className={`sg-node${d.dev ? " dev" : ""}${d.missing ? " missing" : ""}${d.invalid ? " invalid" : ""}`}
      style={ring ? { boxShadow: ring } : undefined}
      title={
        d.missing ? "schema not found" : roleText ? `used as ${roleText}` : undefined
      }
    >
      <Handle type="target" position={Position.Left} />
      <span className="sg-node-name">
        {d.name}
        {d.dev ? " ⚙" : ""}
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

const nodeTypes = { schema: ContractGraphNode };

// The map of just the schemas THIS contract uses: every schema referenced by a
// port/slot/config, plus each of those schemas' transitive dependency ancestors,
// wired by field-dependency edges. Role rings mark the directly-used schemas;
// broken schemas flag red; a used schema that doesn't exist shows as a red-dashed
// "missing" node.
function buildGraph(
  catalog: SchemaCatalog,
  roleMap: Map<string, Role[]>,
  invalid: string[],
): { nodes: Node[]; edges: Edge[] } {
  const schemas = schemasWithCollection(catalog);
  const byName = new Map(schemas.map((s) => [s.name, s]));
  const scalars = new Set(catalog.scalars);
  const invalidSet = new Set(invalid);

  // All dependency edges + directed deps map, for the ancestor closure.
  const allEdges: Edge[] = [];
  const deps = new Map<string, Set<string>>();
  const seen = new Set<string>();
  for (const s of schemas) {
    for (const f of s.fields) {
      const dep = baseType(f.type);
      if (dep === s.name || scalars.has(dep) || !byName.has(dep)) continue;
      (deps.get(s.name) ?? deps.set(s.name, new Set()).get(s.name)!).add(dep);
      const key = `${dep}->${s.name}`;
      if (seen.has(key)) continue;
      seen.add(key);
      allEdges.push({ id: key, source: dep, target: s.name, markerEnd: { type: MarkerType.ArrowClosed, width: 18, height: 18 } });
    }
  }

  // Closure: the directly-used schemas + everything they depend on, transitively.
  // A used name that isn't a real schema (and isn't a scalar) becomes a phantom.
  const ids = new Set<string>();
  const missing = new Set<string>();
  const stack: string[] = [];
  for (const used of roleMap.keys()) {
    if (scalars.has(used)) continue;
    if (byName.has(used)) {
      if (!ids.has(used)) {
        ids.add(used);
        stack.push(used);
      }
    } else {
      missing.add(used);
    }
  }
  while (stack.length) {
    const cur = stack.pop()!;
    for (const dep of deps.get(cur) ?? []) {
      if (!ids.has(dep)) {
        ids.add(dep);
        stack.push(dep);
      }
    }
  }

  const roles = (name: string) =>
    (roleMap.get(name) ?? []).slice().sort((a, b) => ROLE_ORDER.indexOf(a) - ROLE_ORDER.indexOf(b));
  const mk = (id: string, data: ContractNodeData): Node => ({
    id,
    type: "schema",
    position: { x: 0, y: 0 },
    data: data as unknown as Record<string, unknown>,
  });

  const nodes: Node[] = [];
  for (const id of ids) {
    const s = byName.get(id)!;
    nodes.push(
      mk(id, {
        name: s.name,
        dev: s.category === "developer",
        invalid: invalidSet.has(s.name),
        missing: false,
        roles: roles(id),
        fields: s.fields,
      }),
    );
  }
  for (const name of missing) {
    nodes.push(mk(name, { name, dev: false, invalid: false, missing: true, roles: roles(name), fields: [] }));
  }
  const edges = allEdges.filter((e) => ids.has(e.source) && ids.has(e.target));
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

  const prevSigRef = useRef("");

  // Rebuild on catalog/role/validity change. Re-frame (fitView) when the set of
  // used schemas actually changes — a pure re-tint (validity toggle) preserves
  // positions so the layout never jumps.
  useEffect(() => {
    if (!catalog) {
      setNodes([]);
      setEdges([]);
      prevSigRef.current = "";
      return;
    }
    const built = buildGraph(catalog, roleMap, invalidSchemas);
    const sig = built.nodes.map((n) => n.id).sort().join(",");
    const structural = sig !== prevSigRef.current;
    prevSigRef.current = sig;

    if (structural) {
      setNodes(built.nodes);
      if (built.nodes.length) window.requestAnimationFrame(() => void fitView({ duration: 300 }));
    } else {
      setNodes((prev) => {
        const pos = new Map(prev.map((n) => [n.id, n.position]));
        return built.nodes.map((n) => (pos.has(n.id) ? { ...n, position: pos.get(n.id)! } : n));
      });
    }
    setEdges(built.edges);
  }, [catalog, roleMap, invalidSchemas, setNodes, setEdges, fitView]);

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
      {nodes.length === 0 && (
        <div className="sg-graph-hint">
          Add a port, slot or config schema to see the schemas this contract uses.
        </div>
      )}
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
