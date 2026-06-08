import type { CSSProperties } from "react";
import { Handle, Position, type NodeProps, type Node } from "@xyflow/react";
import { CATEGORY_COLORS, getSpec } from "./catalog";
import { useGraphStore } from "../store/useGraphStore";
import { parseInvalidNodeIds } from "../components/ValidationErrors";

// One spec-driven component covers all categories — the only differences are
// which handles to render. Handle ids MUST equal the backend port/slot names
// because edges are serialized using those ids.
export type PipelineNodeData = {
  nodeType: string;                  // backend type string, e.g. "v1_gate"
  config: Record<string, unknown>;
  runTint?: "idle" | "running" | "completed" | "failed" | "paused";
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
  const spec = getSpec(data.nodeType);

  // ── validation marker ─────────────────────────────────────────
  // Subscribe to the store's validation_errors and check if THIS node is
  // mentioned. If so, override border colour with danger red + show a
  // small INVALID badge in the header.
  const isInvalid = useGraphStore((s) => parseInvalidNodeIds(s.validationErrors).has(id));
  // ── end validation marker ─────────────────────────────────────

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
      : CATEGORY_COLORS[spec.category];
  const borderWidth = selected ? 3 : isInvalid ? 3 : 2;

  return (
    <div
      className={isInvalid ? "pn pn-invalid" : "pn"}
      style={{
        border: `${borderWidth}px solid ${borderColor}`,
        borderRadius: 8,
        background: "white",
        minWidth: 180,
        padding: "8px 10px",
        boxShadow: isInvalid
          ? "0 0 0 2px rgba(220,38,38,0.15), 0 1px 2px rgba(0,0,0,0.08)"
          : "0 1px 2px rgba(0,0,0,0.08)",
      }}
    >
      <div
        className="pn-header"
        style={{
          fontSize: 11,
          textTransform: "uppercase",
          letterSpacing: 0.4,
          color: CATEGORY_COLORS[spec.category],
          fontWeight: 700,
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 6,
        }}
      >
        <span>{spec.category}</span>
        {isInvalid && <span className="pn-invalid-badge">INVALID</span>}
      </div>
      <div className="pn-title" style={{ fontWeight: 600, fontSize: 13 }}>
        {spec.label}
      </div>
      <div className="pn-type" style={{ fontSize: 10, color: "#6b7280" }}>
        {spec.type}
      </div>

      {spec.inputs.map((port, i) => {
        const top = inset(i, spec.inputs.length);
        return (
          <Handle
            key={`in-${port}`}
            id={port}
            type="target"
            position={Position.Left}
            style={{ top, background: "#374151" }}
          >
            <span style={labelLeft}>{port}</span>
          </Handle>
        );
      })}

      {spec.outputs.map((slot, i) => {
        const top = inset(i, spec.outputs.length);
        return (
          <Handle
            key={`out-${slot}`}
            id={slot}
            type="source"
            position={Position.Right}
            style={{ top, background: "#374151" }}
          >
            <span style={labelRight}>{slot}</span>
          </Handle>
        );
      })}
    </div>
  );
}

function inset(i: number, n: number): string {
  // Spread handles evenly along the side; if only one, center it.
  if (n <= 1) return "50%";
  const step = 100 / (n + 1);
  return `${step * (i + 1)}%`;
}

const labelLeft: CSSProperties = {
  position: "absolute",
  left: 10,
  top: -7,
  fontSize: 10,
  color: "#374151",
  background: "white",
  padding: "0 3px",
  pointerEvents: "none",
};

const labelRight: CSSProperties = {
  position: "absolute",
  right: 10,
  top: -7,
  fontSize: 10,
  color: "#374151",
  background: "white",
  padding: "0 3px",
  pointerEvents: "none",
};
