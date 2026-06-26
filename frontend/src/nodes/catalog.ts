// Node palette catalog. Fetched at startup from the backend's GET /node-types
// (app/workflow_engine/nodes/catalog.py) — the backend registry is the single
// source of truth, so adding a node in Python needs no frontend edit.
// Call loadCatalog() once before rendering; the exported state is populated then.

import { getNodeTypes } from "../api/client";

// A category is just whatever string the backend emits (e.g. "trigger", "user").
export type Category = string;

export type ConfigField =
  | { kind: "int"; name: string; label: string; default?: number }
  | { kind: "float"; name: string; label: string; default?: number }
  | { kind: "string"; name: string; label: string; default?: string };

// Each port carries a schema = the shape of the payload that flows through it.
// Mirrors the backend's input_ports/output_slots Pydantic models.
export type SchemaField = { name: string; type: string };
export type Port = { name: string; fields: SchemaField[] };

export type NodeSpec = {
  type: string;             // backend type string (e.g. "v1_trigger_1")
  category: Category;
  label: string;            // shown in palette / on node
  description: string;
  inputs: Port[];           // input ports, in display order
  outputs: Port[];          // output slots, in display order
  configFields: ConfigField[];
  // File-input nodes (backend BaseFileNode): the backend suppresses configFields
  // and sets these instead. The UI renders an upload control rather than a form.
  fileInput?: boolean;
  supportedFormats?: string[];  // e.g. [".csv", ".xls"] — drives the picker's accept
  // Present only on dynamic subgraph palette items: the subgraph this node runs.
  // Copied into the dropped node's config so the backend can resolve it. The node
  // `type` is the shared "base_subgraph.{id}" string.
  subgraph_id?: string;
  // Subgraph items only: false when the subgraph was last saved invalid (no
  // boundary mapping). Undefined for static node types (always valid).
  valid?: boolean;
};

// ── live state, populated by loadCatalog() ─────────────────────────
// Stable container references that loadCatalog() MUTATES IN PLACE (never
// reassigns). Reassigning an `export let` is a footgun: getSpec() reads
// SPEC_BY_TYPE via closure so it always sees the latest, but a component that
// imported NODE_CATALOG can keep a stale array reference — which made palette
// cards go blank while the config panel (getSpec) showed the right name. With a
// single, never-replaced array/object, every consumer sees fresh contents.
export const NODE_CATALOG: NodeSpec[] = [];
export const CATEGORY_ORDER: Category[] = [];
const SPEC_BY_TYPE: Record<string, NodeSpec> = {};

export function getSpec(type: string): NodeSpec | undefined {
  return SPEC_BY_TYPE[type];
}

// Known category colors; anything not listed gets a stable color derived from
// its name, so a new backend category renders without touching this file.
const KNOWN_COLORS: Record<string, string> = {
  trigger: "#2f855a",
  user: "#4c51bf",
  processor: "#2b6cb0",
  gate: "#b7791f",
  loop: "#0d9488",
  merger: "#6b46c1",
  sink: "#c53030",
  file: "#0e7490",
  folder: "#b45309",
  subgraph: "#be185d",
};
const FALLBACK_PALETTE = ["#475569", "#9333ea", "#0891b2", "#db2777", "#65a30d", "#ea580c"];

export function categoryColor(category: Category): string {
  if (KNOWN_COLORS[category]) return KNOWN_COLORS[category];
  let hash = 0;
  for (let i = 0; i < category.length; i++) hash = (hash * 31 + category.charCodeAt(i)) | 0;
  return FALLBACK_PALETTE[Math.abs(hash) % FALLBACK_PALETTE.length];
}

type CatalogResponse = { categories: Category[]; nodes: NodeSpec[] };

// Fetch the catalog and populate module state. Throws on network/HTTP error so
// the caller (main.tsx) can surface it instead of rendering an empty palette.
export async function loadCatalog(): Promise<void> {
  const data = (await getNodeTypes()) as CatalogResponse;
  // Mutate in place — see the note on the declarations above.
  NODE_CATALOG.splice(0, NODE_CATALOG.length, ...data.nodes);
  CATEGORY_ORDER.splice(0, CATEGORY_ORDER.length, ...data.categories);
  for (const k of Object.keys(SPEC_BY_TYPE)) delete SPEC_BY_TYPE[k];
  for (const s of data.nodes) SPEC_BY_TYPE[s.type] = s;
}
