import { useEffect } from "react";
import { Handle, Position, useUpdateNodeInternals, type NodeProps, type Node } from "@xyflow/react";
import { specColor, getSpec, SCHEMA_CATALOG, type NodeSpec, type Port } from "./catalog";
import { realSchemaName, schemaFields } from "../lib/schemaTypes";
import { useGraphStore } from "../store/useGraphStore";
import { parseInvalidNodeIds } from "../components/ValidationErrors";
import type { ResourceRef } from "../api/types";
import BindingSlots from "../components/BindingSlots";

// Opaque payload handles reached whole, shown as their name with no fields — a
// FileRef or an HTTP request/response. FolderRef is deliberately absent: it's a
// Collection, so it unpacks one level to `items` like any other Collection.
const NAME_ONLY = new Set(["FileRef", "HttpRequestInput", "HttpRequestOutput"]);

// A port's shape: `portname: SchemaName` plus the schema's fields ONE level
// (nested schemas stay as type names). The backend emits ports as an opaque
// `schema` handle, so recover the real name and resolve its fields from the schema
// catalog; FileRef/HTTP show the name only. Subgraph ports arrive as exploded
// `fields` (no `schema`) and render those directly. Empty ⇒ "(empty)".
function PortShape({ port }: { port: Port }) {
  if (port.schema) {
    const catalog = SCHEMA_CATALOG.current;
    const name = realSchemaName(port.schema, catalog);
    const fields = NAME_ONLY.has(name) ? null : schemaFields(name, catalog);
    return (
      <div className="port-tooltip-schema">
        <code>{name}</code>
        {fields && fields.length > 0 && (
          <ul className="port-tooltip-list">
            {fields.map((f) => (
              <li key={f.name}>
                {f.name}: <code>{f.type}</code>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  if (!port.fields || port.fields.length === 0) {
    return <span className="port-tooltip-empty">(empty)</span>;
  }
  return (
    <ul className="port-tooltip-list">
      {port.fields.map((f) => (
        <li key={f.name}>
          {f.name}: <code>{f.type}</code>
        </li>
      ))}
    </ul>
  );
}

// Per-port hover tooltip — rendered as a styled div child of the Handle.
// `side` controls which way the pill grows (left for inputs, right for outputs).
function PortTooltip({ port, side }: { port: Port; side: "left" | "right" }) {
  return (
    <div className={`port-tooltip port-tooltip-${side}`}>
      <div className="node-tooltip-portname">{port.name}</div>
      <PortShape port={port} />
    </div>
  );
}

// Node-body hover tooltip — same dark-pill style as PortTooltip, but
// renders the full Inputs/Outputs schema with port names + fields.
function NodeTooltip({ spec }: { spec: NodeSpec }) {
  return (
    <div className="node-tooltip">
      <div className="node-tooltip-heading">Inputs</div>
      {spec.inputs.length === 0 ? (
        <span className="port-tooltip-empty">—</span>
      ) : (
        spec.inputs.map((p) => (
          <div key={`nti-${p.name}`} className="node-tooltip-port">
            <div className="node-tooltip-portname">{p.name}</div>
            <PortShape port={p} />
          </div>
        ))
      )}

      <div className="node-tooltip-heading" style={{ marginTop: 6 }}>Outputs</div>
      {spec.outputs.length === 0 ? (
        <span className="port-tooltip-empty">—</span>
      ) : (
        spec.outputs.map((p) => (
          <div key={`nto-${p.name}`} className="node-tooltip-port">
            <div className="node-tooltip-portname">{p.name}</div>
            <PortShape port={p} />
          </div>
        ))
      )}
    </div>
  );
}

// One spec-driven component covers all categories — the only differences are
// which handles to render. Handle ids MUST equal the backend port/slot names
// because edges are serialized using those ids.
export type PipelineNodeData = {
  nodeType: string;                  // backend type string, e.g. "v1_gate"
  config: Record<string, unknown>;
  // alias -> ResourceRef for bindings attached to this node's declared slots.
  bindings?: Record<string, ResourceRef>;
  runTint?: "idle" | "running" | "completed" | "failed" | "paused";
  // View-only: when true, inputs render on the right and outputs on the left
  // (handle `type` is unchanged, so connection rules are unaffected).
  portsSwapped?: boolean;
};

export type PipelineNode = Node<PipelineNodeData, "pipeline">;

const TINT: Record<NonNullable<PipelineNodeData["runTint"]>, string> = {
  idle: "#9ca3af",
  running: "#3b82f6",
  completed: "#16a34a",
  failed: "#dc2626",
  paused: "#d97706",
};

export default function PipelineNode({ id, data, selected }: NodeProps<PipelineNode>) {
  // Subscribe to catalogVersion so the node re-renders when the catalog is
  // (re)loaded — otherwise getSpec() is read once and a subgraph node keeps a
  // stale spec (blank name) after its subgraph is created/renamed. Mirrors Palette.
  // (Consumed via data-catalog-version on the wrapper below so it isn't unused.)
  const catalogVersion = useGraphStore((s) => s.catalogVersion);
  const spec = getSpec(data.nodeType);
  const toggleNodePorts = useGraphStore((s) => s.toggleNodePorts);
  const updateNodeInternals = useUpdateNodeInternals();

  // Visual orientation only. Inputs (target handles) sit Left by default and
  // Right when swapped; outputs (source handles) mirror them. Tooltips grow
  // toward the side the handle is on.
  const swapped = data.portsSwapped ?? false;

  // React Flow caches each node's handle geometry; changing a Handle's
  // `position` prop alone doesn't re-route connected edges (they'd only
  // recompute on the next node re-measure, e.g. a drag). Force the re-measure
  // whenever the swap toggles so edges follow immediately.
  useEffect(() => {
    updateNodeInternals(id);
  }, [swapped, id, updateNodeInternals]);
  const inputPos = swapped ? Position.Right : Position.Left;
  const outputPos = swapped ? Position.Left : Position.Right;
  const inputSide: "left" | "right" = swapped ? "right" : "left";
  const outputSide: "left" | "right" = swapped ? "left" : "right";

  // ── validation marker ─────────────────────────────────────────
  // Subscribe to the store's validation_errors and check if THIS node is
  // mentioned. If so, override border colour with danger red + show a
  // small INVALID badge in the header.
  const isInvalid = useGraphStore((s) => parseInvalidNodeIds(s.validationErrors).has(id));
  // ── end validation marker ─────────────────────────────────────

  // ── live-run tint ─────────────────────────────────────────────
  // Drives the node background colour from the polled status:
  //   pending  -> soft blue
  //   completed -> soft green
  // Cleared automatically when "Clear status" calls resetRun() (both
  // arrays go back to []).
  const isPendingRun   = useGraphStore((s) => s.run.pendingNodeIds.includes(id));
  const isCompletedRun = useGraphStore((s) => s.run.completedNodeIds.includes(id));
  // Awaiting user input → grey, and it wins over the blue "pending" tint
  // (an awaiting node is technically still in-flight / pending).
  const isAwaitingInput = useGraphStore((s) => id in s.run.awaitingInput);
  // The node that failed the run (terminal "failed" payload carries no node
  // lists, so this is how the culprit stays highlighted).
  const isFailedRun = useGraphStore((s) => s.run.failedNode === id);
  const runBg = isFailedRun
    ? "#fee2e2"
    : isAwaitingInput
      ? "#e5e7eb"
      : isPendingRun
        ? "#dbeafe"
        : isCompletedRun
          ? "#dcfce7"
          : "white";
  // ── end live-run tint ─────────────────────────────────────────

  if (!spec) {
    return (
      <div className="pn pn-unknown">
        <strong>Unknown type:</strong> {data.nodeType}
      </div>
    );
  }

  const borderColor = isInvalid
    ? "#dc2626"
    : data.runTint
      ? TINT[data.runTint]
      : specColor(spec);
  const borderWidth = selected ? 3 : isInvalid ? 3 : 2;

  return (
    <div
      className={isInvalid ? "pn pn-invalid" : "pn"}
      data-catalog-version={catalogVersion}
      style={{
        border: `${borderWidth}px solid ${borderColor}`,
        borderRadius: 8,
        background: runBg,
        minWidth: 180,
        padding: "8px 10px",
        boxShadow: isInvalid
          ? "0 0 0 2px rgba(220,38,38,0.15), 0 1px 2px rgba(0,0,0,0.08)"
          : "0 1px 2px rgba(0,0,0,0.08)",
      }}
    >
      <BindingSlots
        nodeId={id}
        slots={spec.bindings ?? {}}
        attached={data.bindings ?? {}}
      />

      <div
        className="pn-header"
        style={{
          fontSize: 11,
          textTransform: "uppercase",
          letterSpacing: 0.4,
          color: specColor(spec),
          fontWeight: 700,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 6,
        }}
      >
        <span>{spec.category}</span>
        <span style={{ display: "flex", alignItems: "center", gap: 6 }}>
          {isInvalid && <span className="pn-invalid-badge">INVALID</span>}
          <button
            type="button"
            className="nodrag pn-swap-btn"
            title={swapped ? "Swap ports back (inputs left)" : "Swap ports (inputs right)"}
            aria-label="Swap input/output sides"
            aria-pressed={swapped}
            onClick={(e) => {
              e.stopPropagation();
              toggleNodePorts(id);
            }}
          >
            ⇄
          </button>
        </span>
      </div>
      <div className="pn-title" style={{ fontWeight: 600, fontSize: 13 }}>
        {spec.label}
      </div>
      <div className="pn-type" style={{ fontSize: 10, color: "#6b7280" }}>
        {/* Subgraph types are "base_subgraph.{uuid}" — show just the family so the
            raw id doesn't leak; the title above already shows the subgraph name. */}
        {spec.subgraph_id ? "base_subgraph" : spec.type}
      </div>

      <NodeTooltip spec={spec} />

      {/* Handles only — port/slot names are shown via styled hover tooltips
          (PortTooltip) rather than inline labels, so they don't overlap the
          node title. Handle id still equals the port/slot name so edge
          serialization works unchanged. */}
      {spec.inputs.map((port, i) => (
        <Handle
          key={`in-${port.name}`}
          id={port.name}
          type="target"
          position={inputPos}
          style={{ top: inset(i, spec.inputs.length), background: "#374151" }}
        >
          <PortTooltip port={port} side={inputSide} />
        </Handle>
      ))}

      {spec.outputs.map((slot, i) => (
        <Handle
          key={`out-${slot.name}`}
          id={slot.name}
          type="source"
          position={outputPos}
          style={{ top: inset(i, spec.outputs.length), background: "#374151" }}
        >
          <PortTooltip port={slot} side={outputSide} />
        </Handle>
      ))}
    </div>
  );
}

function inset(i: number, n: number): string {
  // Spread handles evenly along the side; if only one, center it.
  if (n <= 1) return "50%";
  const step = 100 / (n + 1);
  return `${step * (i + 1)}%`;
}
