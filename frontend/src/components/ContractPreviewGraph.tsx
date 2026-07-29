import { useEffect } from "react";
import {
  Background,
  Controls,
  Handle,
  MarkerType,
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
import { useNodeStore } from "../store/useNodeStore";
import { layoutWithDagre } from "../lib/layout";
import { baseType, schemasWithCollection } from "../lib/schemaTypes";
import type { ContractStructure } from "../store/useNodeStore";
import type { SchemaCatalog, SchemaCatalogField } from "../api/types";

// ── Node components ──────────────────────────────────────────────────
function RootNode({ data }: NodeProps) {
  const d = data as unknown as { label: string };
  return (
    <div className="cp-node cp-root" title="contract">
      <span>{d.label}</span>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function RoleNode({ data }: NodeProps) {
  const d = data as unknown as { label: string; role: string };
  return (
    <div className={`cp-node cp-role cp-role-${d.role}`}>
      <Handle type="target" position={Position.Left} />
      <span>{d.label}</span>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

function PortNode({ data }: NodeProps) {
  const d = data as unknown as { label: string };
  return (
    <div className="cp-node cp-port">
      <Handle type="target" position={Position.Left} />
      <span>{d.label}</span>
      <Handle type="source" position={Position.Right} />
    </div>
  );
}

type SchemaNodeData = { name: string; dev: boolean; invalid: boolean; known: boolean; fields: SchemaCatalogField[] };
function SchemaNode({ data }: NodeProps) {
  const d = data as unknown as SchemaNodeData;
  return (
    <div
      className={`sg-node${d.dev ? " dev" : ""}${d.invalid || !d.known ? " invalid" : ""}`}
      title={!d.known ? "unknown schema" : undefined}
    >
      <Handle type="target" position={Position.Left} />
      <span className="sg-node-name">
        {d.name}
        {d.dev ? " ⚙" : ""}
      </span>
      <div className="node-tooltip">
        <div className="node-tooltip-heading">Fields</div>
        {d.fields.length === 0 ? (
          <span className="port-tooltip-empty">{d.known ? "(no fields)" : "(unknown)"}</span>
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

const nodeTypes = { cpRoot: RootNode, cpRole: RoleNode, cpPort: PortNode, cpSchema: SchemaNode };

const ARROW = { markerEnd: { type: MarkerType.ArrowClosed, width: 16, height: 16 } } as const;

// Rooted preview: contract → role headers → one node per port → the port's schema
// → that schema's transitive dependency ancestors. Schema nodes are shared by base
// name; each schema's dependency edges are emitted exactly once.
function buildRootedGraph(
  structure: ContractStructure,
  catalog: SchemaCatalog,
  invalidSchemas: string[],
): { nodes: Node[]; edges: Edge[] } {
  const schemaByName = new Map(schemasWithCollection(catalog).map((s) => [s.name, s]));
  const invalidSet = new Set(invalidSchemas);
  const nodes: Node[] = [];
  const edges: Edge[] = [];
  const builtSchema = new Set<string>(); // schema node ids already emitted

  nodes.push({ id: "contract", type: "cpRoot", position: { x: 0, y: 0 }, data: { label: structure.name } });

  // Emit an edge parent → schema, then (once per schema) the schema node and its
  // transitive dependency chain via DFS over the catalog's field references.
  const linkSchema = (schemaDisplay: string, parentId: string) => {
    const rootName = baseType(schemaDisplay);
    edges.push({ id: `${parentId}->schema:${rootName}`, source: parentId, target: `schema:${rootName}`, ...ARROW });
    const stack = [rootName];
    while (stack.length) {
      const name = stack.pop()!;
      const id = `schema:${name}`;
      if (builtSchema.has(id)) continue;
      builtSchema.add(id);
      const entry = schemaByName.get(name);
      // Opaque payload handles (FileRef/FolderRef/HTTP) are leaves here — shown as a
      // bare named box, not exploded into scalar fields — matching the node palette
      // and the run() field tree above. Their real fields live in the schema catalog.
      const opaque = !!catalog.opaque_refs?.[name];
      nodes.push({
        id,
        type: "cpSchema",
        position: { x: 0, y: 0 },
        data: {
          name,
          dev: entry?.category === "developer",
          invalid: invalidSet.has(name),
          known: !!entry,
          fields: opaque ? [] : entry?.fields ?? [],
        } satisfies SchemaNodeData,
      });
      if (!entry || opaque) continue;
      for (const f of entry.fields) {
        const dep = baseType(f.type);
        if (!schemaByName.has(dep) || dep === name) continue;
        edges.push({ id: `${id}->schema:${dep}`, source: id, target: `schema:${dep}`, ...ARROW });
        stack.push(dep);
      }
    }
  };

  const roleSection = (role: "in" | "out", label: string, ports: ContractStructure["inputs"]) => {
    if (ports.length === 0) return;
    const roleId = `role:${role}`;
    nodes.push({ id: roleId, type: "cpRole", position: { x: 0, y: 0 }, data: { label, role } });
    edges.push({ id: `contract->${roleId}`, source: "contract", target: roleId, ...ARROW });
    for (const p of ports) {
      const portId = `port:${role}:${p.name}`;
      nodes.push({ id: portId, type: "cpPort", position: { x: 0, y: 0 }, data: { label: p.name } });
      edges.push({ id: `${roleId}->${portId}`, source: roleId, target: portId, ...ARROW });
      if (p.schema) linkSchema(p.schema, portId);
    }
  };

  roleSection("in", "Input ports", structure.inputs);
  roleSection("out", "Output slots", structure.outputs);

  // Config is a single schema — hang it straight off the role header (no port layer).
  if (structure.config) {
    nodes.push({ id: "role:cfg", type: "cpRole", position: { x: 0, y: 0 }, data: { label: "Config schema", role: "cfg" } });
    edges.push({ id: "contract->role:cfg", source: "contract", target: "role:cfg", ...ARROW });
    linkSchema(structure.config, "role:cfg");
  }

  return { nodes: layoutWithDagre(nodes, edges, "LR"), edges };
}

function PreviewGraph() {
  const contract = useNodeStore((s) => s.draft.contract);
  const structure = useNodeStore((s) => s.contractStructure);
  const catalog = useNodeStore((s) => s.schemaCatalog);
  const invalidSchemas = useNodeStore((s) => s.invalidSchemas);

  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const { fitView } = useReactFlow();

  // Structure is loaded by NodeWorkspace; here we just build from it.
  useEffect(() => {
    // Ignore a structure that belongs to a previously-selected contract.
    if (!catalog || !structure || structure.name !== contract) {
      setNodes([]);
      setEdges([]);
      return;
    }
    const built = buildRootedGraph(structure, catalog, invalidSchemas);
    setNodes(built.nodes);
    setEdges(built.edges);
    window.requestAnimationFrame(() => void fitView({ duration: 200 }));
  }, [structure, catalog, invalidSchemas, contract, setNodes, setEdges, fitView]);

  if (!contract) return <div className="muted small schema-graph-empty">Select a contract to preview its schemas.</div>;
  if (!catalog || !structure || structure.name !== contract)
    return <div className="muted small schema-graph-empty">Loading preview…</div>;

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
      <Background />
      <Controls showInteractive={false} />
    </ReactFlow>
  );
}

export default function ContractPreviewGraph() {
  return (
    <ReactFlowProvider>
      <PreviewGraph />
    </ReactFlowProvider>
  );
}
