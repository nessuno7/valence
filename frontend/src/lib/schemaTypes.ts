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
