import { create } from "zustand";
import {
  createSchema,
  deleteSchema,
  getSchema,
  getSchemaTypes,
  listSchemas,
  toApiError,
  updateSchema,
  validateSchemas,
} from "../api/client";
import type {
  SchemaCatalog,
  SchemaDetail,
  SchemaListItem,
  SchemaPayload,
  SchemaSaveResponse,
} from "../api/types";
import { useContractStore } from "./useContractStore";

// State for the schema authoring studio. Holds the user's schema list + the full
// catalog (developer + user, for the type picker and dependency graph), plus the
// currently-selected schema (null = a fresh "new schema" draft).
type SchemaStore = {
  list: SchemaListItem[];
  catalog: SchemaCatalog | null;
  // Broken schema name → its errors, flagged red. Rebuilt wholesale by refresh
  // (which now runs the global scan) and after a delete — but never on plain
  // save/load, which only reconcile the single saved schema's own flag (see save).
  invalid: Record<string, string[]>;
  // Name of the schema whose last save/update threw (422 unknown ref / 409 clash),
  // flagged red alongside `invalid`. Cleared on the next successful save.
  errorName: string | null;
  selectedId: string | null; // null ⇒ new-draft
  selectedDev: string | null; // dev schema name being viewed read-only (null otherwise)
  editing: SchemaDetail | null; // loaded detail for selectedId (raw field specs)
  loading: boolean;
  error: string | null;

  // Refetch list + catalog, re-run the whole-graph validity scan, then cascade to
  // contracts (which cascade to nodes). The single unified "Refresh" action.
  refresh: () => Promise<void>;
  // Select a schema to edit (loads its detail), or null for a new draft.
  select: (id: string | null) => Promise<void>;
  // View a built-in (developer) schema read-only, by name. Its fields come from
  // the already-loaded catalog — dev schemas aren't in the DB, so there's nothing
  // to fetch and nothing to edit.
  selectDev: (name: string) => void;
  // Create (selectedId null) or update the selected schema, then refresh and
  // re-select the saved row. Throws on 422/409 for the caller to surface.
  save: (payload: SchemaPayload) => Promise<SchemaSaveResponse>;
  remove: (id: string) => Promise<void>;
};

export const useSchemaStore = create<SchemaStore>((set, get) => ({
  list: [],
  catalog: null,
  invalid: {},
  errorName: null,
  selectedId: null,
  selectedDev: null,
  editing: null,
  loading: false,
  error: null,

  refresh: async () => {
    set({ loading: true, error: null });
    try {
      const [list, catalog, validation] = await Promise.all([listSchemas(), getSchemaTypes(), validateSchemas()]);
      set({ list, catalog, invalid: validation.invalid, loading: false });
    } catch (e) {
      set({ error: toApiError(e).message, loading: false });
    }
    // Schemas feed contracts and (transitively) nodes: cascade so their lists,
    // pickers, dependency graphs and flags all rebuild.
    await useContractStore.getState().refresh();
  },

  select: async (id) => {
    set({ selectedId: id, selectedDev: null, error: null });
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

  selectDev: (name) => set({ selectedDev: name, selectedId: null, editing: null, error: null }),

  save: async (payload) => {
    const { selectedId } = get();
    try {
      const res = selectedId
        ? await updateSchema(selectedId, payload)
        : await createSchema(payload);
      // Reconcile only THIS schema's flag from its own save result for instant
      // feedback; the authoritative global scan follows in refresh(). A
      // 2xx-but-invalid save (e.g. a cycle) still flags red; a now-valid one clears.
      set((s) => {
        const invalid = { ...s.invalid };
        if (res.valid) delete invalid[res.name];
        else invalid[res.name] = res.validation_errors;
        return { invalid, errorName: null };
      });
      // refresh() re-scans schemas and cascades to contracts + nodes (both cache the
      // schema catalog for pickers/graphs), so everything downstream rebuilds.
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
    set((s) => ({
      selectedId: s.selectedId === id ? null : s.selectedId,
      editing: s.selectedId === id ? null : s.editing,
      errorName: s.errorName === name ? null : s.errorName,
    }));
    // Deleting a schema can strand its dependents (dangling refs) and, in turn, the
    // contracts and nodes built on them. refresh() re-runs the whole-graph scan and
    // cascades to contracts → nodes, rebuilding every list, picker, graph and flag.
    await get().refresh();
  },
}));
