import { create } from "zustand";
import {
  createContract,
  deleteContract,
  getContract,
  getContractTypes,
  getSchemaTypes,
  listContracts,
  toApiError,
  updateContract,
  validateContracts,
  validateSchemas,
} from "../api/client";
import type {
  ContractCatalogEntry,
  ContractDetail,
  ContractListItem,
  ContractPayload,
  ContractSaveResponse,
  SchemaCatalog,
  SchemaTypeSpec,
} from "../api/types";
import { useNodeStore } from "./useNodeStore";

// One row of the port/slot "add field" editor: a port/slot name, the base schema
// it carries, and an optional one-level container wrapper ("" = none). `key` is a
// stable React key (name is user-editable so can't be one).
export type PortRow = { key: string; name: string; schema: string; container: string };
// The live, editable contract the form mutates and the dependency graph reads.
export type ContractDraft = {
  name: string;
  inputs: PortRow[];
  outputs: PortRow[];
  config: string | null; // config schema name, or null for "no config"
};

let rowSeq = 0;
const row = (name = "", schema = "", container = ""): PortRow => ({ key: `p${rowSeq++}`, name, schema, container });
const blankDraft = (): ContractDraft => ({ name: "", inputs: [], outputs: [], config: null });

// spec → row: record the OUTERMOST container (the form supports one level) and
// unwrap to the innermost base name; deeper nesting collapses to a single wrapper.
// Mirrors SchemaForm.specToRow.
function specToRow(name: string, spec: SchemaTypeSpec): PortRow {
  let s: SchemaTypeSpec = spec;
  let container = "";
  if (typeof s === "object" && s !== null) {
    container = s.container;
    while (typeof s === "object" && s !== null) s = s.arg;
  }
  return row(name, s, container);
}

function rowToSpec(r: PortRow): SchemaTypeSpec {
  return r.container ? { container: r.container, arg: r.schema } : r.schema;
}

function detailToDraft(d: ContractDetail): ContractDraft {
  return {
    name: d.name,
    inputs: Object.entries(d.input_ports).map(([name, spec]) => specToRow(name, spec)),
    outputs: Object.entries(d.output_slots).map(([name, spec]) => specToRow(name, spec)),
    config: d.config_schema,
  };
}

function catalogToDraft(e: ContractCatalogEntry): ContractDraft {
  return {
    name: e.type,
    inputs: e.inputs.map((p) => row(p.name, p.schema)),
    outputs: e.outputs.map((p) => row(p.name, p.schema)),
    config: e.config_schema,
  };
}

type ContractStore = {
  list: ContractListItem[]; // the user's contracts
  devContracts: ContractCatalogEntry[]; // built-in (read-only) contracts
  schemaCatalog: SchemaCatalog | null; // all dev+user schemas (picker + graph)
  invalidSchemas: string[]; // user schema names that don't build (excluded from picker)
  invalid: Record<string, string[]>; // Validate all: contract name → errors
  validating: boolean;

  selectedId: string | null; // user contract being edited (null when new/dev)
  selectedDev: string | null; // dev contract being viewed read-only
  editing: ContractDetail | null; // loaded detail for selectedId (for valid/errors)
  draft: ContractDraft; // live editable state

  loading: boolean;
  error: string | null;

  refresh: () => Promise<void>;
  validateAll: () => Promise<void>;
  selectNew: () => void;
  selectUser: (id: string) => Promise<void>;
  selectDev: (name: string) => void;

  setName: (name: string) => void;
  addInput: () => void;
  addOutput: () => void;
  setInput: (key: string, patch: Partial<PortRow>) => void;
  setOutput: (key: string, patch: Partial<PortRow>) => void;
  removeInput: (key: string) => void;
  removeOutput: (key: string) => void;
  setConfig: (schema: string | null) => void;

  save: () => Promise<ContractSaveResponse>;
  remove: (id: string) => Promise<void>;
};

export const useContractStore = create<ContractStore>((set, get) => ({
  list: [],
  devContracts: [],
  schemaCatalog: null,
  invalidSchemas: [],
  invalid: {},
  validating: false,
  selectedId: null,
  selectedDev: null,
  editing: null,
  draft: blankDraft(),
  loading: false,
  error: null,

  refresh: async () => {
    set({ loading: true, error: null });
    try {
      const [list, catalog, schemaCatalog, schemaValidation] = await Promise.all([
        listContracts(),
        getContractTypes(),
        getSchemaTypes(),
        validateSchemas(),
      ]);
      const invalidSchemas = Object.keys(schemaValidation.invalid);
      set({ list, devContracts: catalog.contracts, schemaCatalog, invalidSchemas, loading: false });
    } catch (e) {
      set({ error: toApiError(e).message, loading: false });
    }
  },

  validateAll: async () => {
    set({ validating: true });
    try {
      const res = await validateContracts();
      set({ invalid: res.invalid });
    } catch (e) {
      set({ error: toApiError(e).message });
    } finally {
      set({ validating: false });
    }
  },

  selectNew: () => set({ selectedId: null, selectedDev: null, editing: null, draft: blankDraft(), error: null }),

  selectUser: async (id) => {
    set({ selectedId: id, selectedDev: null, error: null });
    try {
      const d = await getContract(id);
      if (get().selectedId === id) set({ editing: d, draft: detailToDraft(d) });
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  selectDev: (name) => {
    const entry = get().devContracts.find((c) => c.type === name);
    if (!entry) return;
    set({ selectedDev: name, selectedId: null, editing: null, draft: catalogToDraft(entry), error: null });
  },

  setName: (name) => set((s) => ({ draft: { ...s.draft, name } })),
  addInput: () => set((s) => ({ draft: { ...s.draft, inputs: [...s.draft.inputs, row()] } })),
  addOutput: () => set((s) => ({ draft: { ...s.draft, outputs: [...s.draft.outputs, row()] } })),
  setInput: (key, patch) =>
    set((s) => ({ draft: { ...s.draft, inputs: s.draft.inputs.map((r) => (r.key === key ? { ...r, ...patch } : r)) } })),
  setOutput: (key, patch) =>
    set((s) => ({ draft: { ...s.draft, outputs: s.draft.outputs.map((r) => (r.key === key ? { ...r, ...patch } : r)) } })),
  removeInput: (key) => set((s) => ({ draft: { ...s.draft, inputs: s.draft.inputs.filter((r) => r.key !== key) } })),
  removeOutput: (key) => set((s) => ({ draft: { ...s.draft, outputs: s.draft.outputs.filter((r) => r.key !== key) } })),
  setConfig: (schema) => set((s) => ({ draft: { ...s.draft, config: schema } })),

  save: async () => {
    const { selectedId, draft } = get();
    const toPorts = (rows: PortRow[]) =>
      Object.fromEntries(rows.filter((r) => r.name.trim()).map((r) => [r.name.trim(), rowToSpec(r)]));
    const payload: ContractPayload = {
      name: draft.name.trim(),
      input_ports: toPorts(draft.inputs),
      output_slots: toPorts(draft.outputs),
      config_schema: draft.config || null,
    };
    const res = selectedId ? await updateContract(selectedId, payload) : await createContract(payload);
    // Reconcile only this contract's flag from its own result (no global scan —
    // that's Validate all). A 2xx-but-invalid save still flags; a now-valid clears.
    set((s) => {
      const invalid = { ...s.invalid };
      if (res.valid) delete invalid[res.name];
      else invalid[res.name] = res.validation_errors;
      return { invalid };
    });
    await get().refresh();
    // Nodes cache the contract catalog (type dropdown, preview graph), so propagate
    // downstream or the Node studio's contract list stays stale until manual refresh.
    await useNodeStore.getState().refresh();
    await get().selectUser(res.id);
    return res;
  },

  remove: async (id) => {
    const name = get().list.find((l) => l.id === id)?.name;
    await deleteContract(id);
    set((s) => {
      const invalid = { ...s.invalid };
      if (name) delete invalid[name];
      return {
        invalid,
        selectedId: s.selectedId === id ? null : s.selectedId,
        editing: s.selectedId === id ? null : s.editing,
        draft: s.selectedId === id ? blankDraft() : s.draft,
      };
    });
    await get().refresh();
    // A deleted contract strands the nodes bound to it. Refresh drops it from the
    // node store's dropdown; validateAll re-flags the nodes that just broke.
    await useNodeStore.getState().refresh();
    await useNodeStore.getState().validateAll();
  },
}));
