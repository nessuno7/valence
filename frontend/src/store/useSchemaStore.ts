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
import { useNodeStore } from "./useNodeStore";

// State for the schema authoring studio. Holds the user's schema list + the full
// catalog (developer + user, for the type picker and dependency graph), plus the
// currently-selected schema (null = a fresh "new schema" draft).
type SchemaStore = {
  list: SchemaListItem[];
  catalog: SchemaCatalog | null;
  // Broken schema name → its errors, flagged red. Rebuilt wholesale by "Validate
  // all" (validateAll) and after a delete (remove) — but never on plain
  // save/load, which only reconcile the single saved schema's own flag (see save).
  invalid: Record<string, string[]>;
  // Name of the schema whose last save/update threw (422 unknown ref / 409 clash),
  // flagged red alongside `invalid`. Cleared on the next successful save.
  errorName: string | null;
  validating: boolean; // a "Validate all" scan is in flight
  selectedId: string | null; // null ⇒ new-draft
  selectedDev: string | null; // dev schema name being viewed read-only (null otherwise)
  editing: SchemaDetail | null; // loaded detail for selectedId (raw field specs)
  loading: boolean;
  error: string | null;

  // Refetch list + catalog together (both change on any create/update/delete).
  // Deliberately does NOT re-run the global validity scan.
  refresh: () => Promise<void>;
  // Explicit whole-graph check (the "Validate all" button) — the only thing that
  // rebuilds `invalid` from scratch via GET /schemas/validate.
  validateAll: () => Promise<void>;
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
  validating: false,
  selectedId: null,
  selectedDev: null,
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
      set({ invalid: (await validateSchemas()).invalid });
    } catch (e) {
      set({ error: toApiError(e).message });
    } finally {
      set({ validating: false });
    }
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
      // Reconcile only THIS schema's flag from its own save result — no global
      // scan (that's Validate all's job). A 2xx-but-invalid save (e.g. a cycle)
      // still flags red; a now-valid one clears. Editing a base type can silently
      // break dependents; those surface on the next Validate all.
      set((s) => {
        const invalid = { ...s.invalid };
        if (res.valid) delete invalid[res.name];
        else invalid[res.name] = res.validation_errors;
        return { invalid, errorName: null };
      });
      await get().refresh();
      // Schemas feed contracts and nodes: both stores cache the schema catalog
      // (pickers, dependency graphs), so a save must propagate downstream or their
      // lists stay stale until a manual refresh.
      await Promise.all([
        useContractStore.getState().refresh(),
        useNodeStore.getState().refresh(),
      ]);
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
    await get().refresh();
    // Deleting a schema can strand its dependents (their refs now dangle), so
    // re-run the whole-graph scan. This rebuilds `invalid` authoritatively (the
    // deleted schema drops out, newly-broken dependents flag red) — surfacing in
    // both the list and the dependency graph.
    await get().validateAll();
    // A deleted schema also strands contracts that referenced it, and in turn the
    // nodes bound to those contracts. Both are separate client-side caches, so
    // re-run their scans too: refresh() updates their pickers + lists, validateAll()
    // re-flags what just broke.
    await useContractStore.getState().refresh();
    await useContractStore.getState().validateAll();
    await useNodeStore.getState().refresh();
    await useNodeStore.getState().validateAll();
  },
}));
