// Node palette catalog. Fetched at startup from the backend's GET /node-types
// (app/workflow_engine/nodes/catalog.py) — the backend registry is the single
// source of truth, so adding a node in Python needs no frontend edit.
// Call loadCatalog() once before rendering; the exported state is populated then.

import { getNodeTypes, getSchemaTypes } from "../api/client";
import type { SchemaCatalog } from "../api/types";

// A category is just whatever string the backend emits (e.g. "trigger", "user").
export type Category = string;

export type ConfigField =
  | { kind: "int"; name: string; label: string; default?: number }
  | { kind: "float"; name: string; label: string; default?: number }
  | { kind: "bool"; name: string; label: string; default?: boolean }
  | { kind: "string"; name: string; label: string; default?: string }
  | { kind: "select"; name: string; label: string; options: string[]; default?: string };

// Each port carries a schema = the shape of the payload that flows through it.
// Mirrors the backend's input_ports/output_slots Pydantic models. The palette
// collapses a port to a single `schema` label ("file", "HttpRequestInput");
// subgraph ports still arrive as exploded `fields` (persisted pre-collapse), so
// both are optional and the renderers prefer `schema` when present.
export type SchemaField = { name: string; type: string };
export type Port = { name: string; schema?: string; fields?: SchemaField[] };

export type NodeSpec = {
  type: string;             // backend type string (e.g. "v1_trigger_1")
  category: Category;
  color?: string;           // palette/border color from the backend node class; absent ⇒ hash fallback
  label: string;            // shown in palette / on node
  description: string;
  inputs: Port[];           // input ports, in display order
  outputs: Port[];          // output slots, in display order
  configFields: ConfigField[];
  // Named binding slots this node accepts: alias -> kind (e.g. { sales: "db" }).
  // Backend app/workflow_engine/nodes/base.py binding_kinds. Absent/empty ⇒ the
  // node takes no bindings and shows no slots. Drives the node's top-edge picker.
  bindings?: Record<string, string>;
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

// The schema catalog (GET /schema-types) alongside the node catalog, so the graph
// editor's palette (#3) and canvas tooltips (#4) can recover a port's real schema
// name from its opaque handle and unpack one level of fields. Mutated in place
// (a stable holder) for the same freshness reason as NODE_CATALOG above; loaded by
// loadCatalog(). Consumers read SCHEMA_CATALOG.current and re-render on catalogVersion.
export const SCHEMA_CATALOG: { current: SchemaCatalog | null } = { current: null };

export function getSpec(type: string): NodeSpec | undefined {
  return SPEC_BY_TYPE[type];
}

// Node colors come from the backend node classes (NodeSpec.color), resolved via
// MRO so each node inherits its closest family base's color. Color is NOT uniform
// within a category (e.g. file processors and llm processors are both "processor"
// but differ), so resolve per node. A node/category with no color falls back to a
// stable hash of the category name.
const FALLBACK_PALETTE = ["#475569", "#9333ea", "#0891b2", "#db2777", "#65a30d", "#ea580c"];

export function categoryColor(category: Category): string {
  let hash = 0;
  for (let i = 0; i < category.length; i++) hash = (hash * 31 + category.charCodeAt(i)) | 0;
  return FALLBACK_PALETTE[Math.abs(hash) % FALLBACK_PALETTE.length];
}

// A node's own backend color, falling back to the category hash. Prefer this over
// categoryColor for anything that renders a specific node.
export function specColor(spec: NodeSpec): string {
  return spec.color ?? categoryColor(spec.category);
}

type CatalogResponse = { categories: Category[]; nodes: NodeSpec[] };

// Last ETag seen, so repeat loads (e.g. after a subgraph save) can 304 and skip
// re-applying an unchanged catalog.
let catalogEtag: string | null = null;

// Fetch the catalog and populate module state. Throws on network/HTTP error so
// the caller (main.tsx) can surface it instead of rendering an empty palette.
export async function loadCatalog(): Promise<void> {
  const [res, schema] = await Promise.all([getNodeTypes(catalogEtag), getSchemaTypes()]);
  SCHEMA_CATALOG.current = schema; // refresh unconditionally (node catalog may 304 below)
  if (res.notModified || !res.data) return; // unchanged → keep current catalog
  catalogEtag = res.etag;
  const data = res.data as CatalogResponse;
  // Mutate in place — see the note on the declarations above.
  NODE_CATALOG.splice(0, NODE_CATALOG.length, ...data.nodes);
  CATEGORY_ORDER.splice(0, CATEGORY_ORDER.length, ...data.categories);
  for (const k of Object.keys(SPEC_BY_TYPE)) delete SPEC_BY_TYPE[k];
  for (const s of data.nodes) SPEC_BY_TYPE[s.type] = s;
}
