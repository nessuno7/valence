import type { SchemaCatalog, SchemaCatalogEntry, SchemaCatalogField, SchemaTypeSpec } from "../api/types";

// A raw type spec (string, or {container, arg}) → its display string. Mirrors the
// backend's schemas/catalog.py _spec_name: "Collection[IntBox]", "list[int]", etc.
export function specName(spec: SchemaTypeSpec): string {
  return typeof spec === "string" ? spec : `${spec.container}[${specName(spec.arg)}]`;
}

// "Collection" is registered on the backend as a CONTAINER (registry.CONTAINERS,
// via map_schema.py) yet is a real schema class (a BaseModel). So the dependency
// graphs must treat it as an actual schema node, not a transparent wrapper the
// way list[…] is: "Collection[FileRef]" and bare "Collection" both reference the
// Collection schema itself.
export const COLLECTION = "Collection";

// Strip transparent container wrappers ("list[IntBox]" → "IntBox") down to the
// referenced base schema name. Collection is NOT transparent — as soon as it is
// the outermost wrapper (or the bare type) the reference IS Collection.
export function baseType(display: string): string {
  let t = display.trim();
  // Optional fields arrive as an "X | None" union (the backend's _type_name
  // renders `str | None` verbatim). Drop the None arm so the reference resolves
  // to its inner scalar/schema instead of being flagged a missing type. A real
  // multi-type union (no None) is left intact — it isn't a single reference.
  const arms = t.split("|").map((p) => p.trim()).filter((p) => p !== "None" && p !== "NoneType");
  if (arms.length === 1) t = arms[0];
  let m: RegExpMatchArray | null;
  while ((m = t.match(/^(\w+)\[(.*)\]$/))) {
    if (m[1] === COLLECTION) return COLLECTION;
    t = m[2].trim();
  }
  return t;
}

// Synthetic catalog entry for Collection so the graphs render it as a (developer)
// schema node and never flag it "missing". Fieldless, matching how the backend
// treats developer schemas as opaque built-ins (developer_schema_dict → {}).
export function collectionEntry(): SchemaCatalogEntry {
  return { name: COLLECTION, category: "developer", fields: [] };
}

// Recover the real schema name the backend collapsed to an opaque palette label.
// The node catalog emits ports as their opaque handle ("file"/"folder"); node-facing
// views that want the real name ("FileRef"/"FolderRef") invert catalog.opaque_refs
// (schema name -> label). HTTP labels already equal their names, and any non-opaque
// label (a normal schema name) passes straight through.
export function realSchemaName(label: string, catalog: SchemaCatalog | null): string {
  const refs = catalog?.opaque_refs;
  if (refs) {
    for (const [name, lbl] of Object.entries(refs)) {
      if (lbl === label) return name;
    }
  }
  return label;
}

// The catalog's schemas plus Collection (appended once, if the backend hasn't
// already surfaced it as a real schema).
export function schemasWithCollection(catalog: SchemaCatalog): SchemaCatalogEntry[] {
  return catalog.schemas.some((s) => s.name === COLLECTION)
    ? catalog.schemas
    : [...catalog.schemas, collectionEntry()];
}

// The type argument of a Collection display type: "Collection[FileRef]" → "FileRef";
// bare "Collection" or a non-Collection type → null. Only the outermost wrapper.
export function collectionArg(display: string): string | null {
  const m = display.trim().match(/^Collection\[(.*)\]$/);
  return m ? m[1].trim() : null;
}

// Bare builtin type names the backend's _type_name emits but that the catalog
// does NOT list in `scalars` — they're primitive leaves, never a reference to a
// registered schema. (`Any` renders as "typing.Any", list-of-any inner as "any".)
const NON_REFERENCE_PRIMITIVES = new Set([
  "dict",
  "Any", // Python 3.11+ renders typing.Any via its class __name__ → "Any"
  "any",
  "bytes",
  "object",
  "tuple",
  "set",
  "None",
  "NoneType",
]);

// Whether a field's display type points at another schema (a registered one, or a
// genuinely-missing name), as opposed to a primitive / enum / mapping leaf. Any
// real reference is a single identifier; the shapes _type_name renders for
// non-references — Literal/union enums ("GET | POST"), dotted builtins
// ("typing.Any"), mapping args ("dict[str, str]" → "str, str") — aren't, so they
// resolve to a leaf and must not draw a "missing" edge in the schema graph.
export function isSchemaReference(
  display: string,
  names: Set<string>,
  scalars: Set<string>,
): boolean {
  const dep = baseType(display);
  if (names.has(dep)) return true; // a registered schema
  if (scalars.has(dep) || NON_REFERENCE_PRIMITIVES.has(dep)) return false;
  return /^[A-Za-z_]\w*$/.test(dep); // a bare identifier ⇒ a (possibly missing) schema name
}

// Every schema this display type references, at ALL generic levels — unlike
// baseType (one base), it keeps both a Collection wrapper and its arg:
// "Collection[IntBox]" → ["Collection", "IntBox"], "list[FileRef]" → ["FileRef"],
// "Collection[Collection[IntBox]]" → ["Collection", "Collection", "IntBox"].
// Transparent containers (list/set/…) contribute no node; Collection does (it's a
// real schema). Scalars/enums/mappings and multi-type unions resolve to no refs.
export function schemaReferences(
  display: string,
  names: Set<string>,
  scalars: Set<string>,
): string[] {
  let t = display.trim();
  // Optional "X | None": keep the inner arm; a real multi-type union is a leaf.
  const arms = t.split("|").map((p) => p.trim()).filter((p) => p !== "None" && p !== "NoneType");
  if (arms.length !== 1) return [];
  t = arms[0];
  const refs: string[] = [];
  let m: RegExpMatchArray | null;
  while ((m = t.match(/^(\w+)\[(.*)\]$/))) {
    if (m[1] === COLLECTION) refs.push(COLLECTION);
    t = m[2].trim();
  }
  if (isSchemaReference(t, names, scalars)) refs.push(t); // innermost base type
  return refs;
}

// Fields to preview for a display type, resolving Collection to its real generic
// shape — Collection[X] has a single field `items: list[X]`. Otherwise: the
// referenced catalog schema's fields, or null for a scalar/unknown leaf.
//
// NOTE: this is the ONE place that encodes Collection's internal shape. If the
// backend ever surfaces Collection in /schema-types with its field template
// (e.g. items: list[T]), read it from the catalog here and substitute the arg for
// T instead of hardcoding — so a Collection change on the backend flows through.
export function schemaFields(
  display: string,
  catalog: SchemaCatalog | null,
): SchemaCatalogField[] | null {
  const t = display.trim();
  if (t === COLLECTION || collectionArg(t) !== null) {
    return [{ name: "items", type: `list[${collectionArg(t) ?? "T"}]` }];
  }
  return catalog?.schemas.find((s) => s.name === baseType(t))?.fields ?? null;
}
