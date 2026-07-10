import { create } from "zustand";
import {
  createSchema,
  deleteSchema,
  getInvalidSchemas,
  getSchema,
  getSchemaTypes,
  listSchemas,
  toApiError,
  updateSchema,
} from "../api/client";
import type {
  SchemaCatalog,
  SchemaDetail,
  SchemaListItem,
  SchemaPayload,
  SchemaSaveResponse,
} from "../api/types";

// State for the schema authoring studio. Holds the user's schema list + the full
// catalog (developer + user, for the type picker and dependency graph), plus the
// currently-selected schema (null = a fresh "new schema" draft).
type SchemaStore = {
  list: SchemaListItem[];
  catalog: SchemaCatalog | null;
  // Names of schemas flagged red. Only refreshed wholesale by an explicit
  // "Validate all" (validateAll) — never on save/load — plus per-schema tweaks
  // from a single save's own result (see save).
  invalid: string[];
  // Name of the schema whose last save/update threw (422 unknown ref / 409 clash),
  // flagged red alongside `invalid`. Cleared on the next successful save.
  errorName: string | null;
  validating: boolean; // a "Validate all" scan is in flight
  selectedId: string | null; // null ⇒ new-draft
  editing: SchemaDetail | null; // loaded detail for selectedId (raw field specs)
  loading: boolean;
  error: string | null;

  // Refetch list + catalog together (both change on any create/update/delete).
  // Deliberately does NOT re-run the global validity scan.
  refresh: () => Promise<void>;
  // Explicit whole-graph check (the "Validate all" button) — the only thing that
  // rebuilds `invalid` from scratch via GET /schemas/invalid.
  validateAll: () => Promise<void>;
  // Select a schema to edit (loads its detail), or null for a new draft.
  select: (id: string | null) => Promise<void>;
  // Create (selectedId null) or update the selected schema, then refresh and
  // re-select the saved row. Throws on 422/409 for the caller to surface.
  save: (payload: SchemaPayload) => Promise<SchemaSaveResponse>;
  remove: (id: string) => Promise<void>;
};

export const useSchemaStore = create<SchemaStore>((set, get) => ({
  list: [],
  catalog: null,
  invalid: [],
  errorName: null,
  validating: false,
  selectedId: null,
  editing: null,
  loading: false,
  error: null,

  refresh: async () => {
    set({ loading: true, error: null });
    try {
      const [list, catalog] = await Promise.all([listSchemas(), getSchemaTypes()]);
      set({ list, catalog, loading: false });
    } catch (e) {
      set({ error: toApiError(e).message, loading: false });
    }
  },

  validateAll: async () => {
    set({ validating: true });
    try {
      set({ invalid: await getInvalidSchemas() });
    } catch (e) {
      set({ error: toApiError(e).message });
    } finally {
      set({ validating: false });
    }
  },

  select: async (id) => {
    set({ selectedId: id, error: null });
    if (id === null) {
      set({ editing: null });
      return;
    }
    try {
      const detail = await getSchema(id);
      // Guard against a stale response if the selection changed mid-flight.
      if (get().selectedId === id) set({ editing: detail });
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  save: async (payload) => {
    const { selectedId } = get();
    try {
      const res = selectedId
        ? await updateSchema(selectedId, payload)
        : await createSchema(payload);
      // Reconcile only THIS schema's flag from its own save result — no global
      // scan (that's Validate all's job). A 2xx-but-invalid save (e.g. a cycle)
      // still flags red; a now-valid one clears. Editing a base type can silently
      // break dependents; those surface on the next Validate all.
      set((s) => {
        const invalid = s.invalid.filter((n) => n !== res.name);
        if (!res.valid) invalid.push(res.name);
        return { invalid, errorName: null };
      });
      await get().refresh();
      await get().select(res.id);
      return res;
    } catch (e) {
      // Thrown error (422/409): the write was rejected — flag the attempted schema
      // red here for immediate feedback (the global scan won't catch it).
      set({ errorName: payload.name });
      throw e;
    }
  },

  remove: async (id) => {
    const name = get().list.find((l) => l.id === id)?.name;
    await deleteSchema(id);
    // A deleted schema can't be invalid — drop it from the flags/count. Schemas
    // that referenced it are still stale until the next Validate all (by design).
    set((s) => ({
      selectedId: s.selectedId === id ? null : s.selectedId,
      editing: s.selectedId === id ? null : s.editing,
      invalid: name ? s.invalid.filter((n) => n !== name) : s.invalid,
      errorName: s.errorName === name ? null : s.errorName,
    }));
    await get().refresh();
  },
}));
