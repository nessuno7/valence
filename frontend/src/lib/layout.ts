import dagre from "@dagrejs/dagre";
import type { Edge, Node } from "@xyflow/react";

// Fallback node size, used before React Flow has measured a node's DOM (e.g. the
// very first layout pass) or for a node without a measured size yet.
const FALLBACK = { width: 180, height: 60 };

// Auto-layout nodes with dagre. `direction` is dagre's rankdir; "LR" produces a
// left-to-right tree, matching our nodes' inputs-left / outputs-right handles.
// Every node field is preserved — only `position` is replaced. Uses each node's
// measured size when available so spacing reflects the real dimensions.
export function layoutWithDagre<N extends Node>(
  nodes: N[],
  edges: Edge[],
  direction: "LR" | "TB" = "LR",
): N[] {
  const g = new dagre.graphlib.Graph().setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: direction, nodesep: 40, ranksep: 90 });

  const dims = (n: N) => ({
    width: n.measured?.width ?? n.width ?? FALLBACK.width,
    height: n.measured?.height ?? n.height ?? FALLBACK.height,
  });

  for (const n of nodes) g.setNode(n.id, dims(n));
  for (const e of edges) g.setEdge(e.source, e.target);

  dagre.layout(g);

  return nodes.map((n) => {
    const p = g.node(n.id) as { x: number; y: number } | undefined;
    if (!p) return n; // isolated/unknown — leave in place
    const { width, height } = dims(n);
    // dagre returns each node's CENTER; React Flow positions from the top-left.
    return { ...n, position: { x: p.x - width / 2, y: p.y - height / 2 } };
  });
}
