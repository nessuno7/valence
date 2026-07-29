import { create } from "zustand";
import {
  createNode,
  deleteNode,
  getContract,
  getContractTypes,
  getNode,
  getNodeBaseTypes,
  getSchemaTypes,
  listContracts,
  listNodes,
  toApiError,
  updateNode,
  validateContracts,
  validateNodes,
  validateSchemas,
} from "../api/client";
import type {
  ContractCatalogEntry,
  ContractListItem,
  NodeBaseType,
  NodeDefinitionPayload,
  NodeDetail,
  NodeListItem,
  NodeSaveResponse,
  SchemaCatalog,
} from "../api/types";
import { specName } from "../lib/schemaTypes";

// Does the picked base type need a `run()` snippet? Unknown type → false (nothing
// to author against). Drives the code editor's visibility and the save payload.
export const requiresCode = (baseTypes: NodeBaseType[], type: string): boolean =>
  baseTypes.find((b) => b.type === type)?.requires_code ?? false;

// Author-facing code guidance for the picked base type (shown in the editor's Help
// panel). Unknown type → empty string.
export const codeInstructions = (baseTypes: NodeBaseType[], type: string): string =>
  baseTypes.find((b) => b.type === type)?.code_instructions ?? "";

// One row of a key/value editor: a stable React key plus the editable pair.
// Used for config_labels (k=config field, v=label) and bindings (k=alias, v=kind).
export type KVRow = { key: string; k: string; v: string };
// The live, editable node the form mutates.
export type NodeDraft = {
  name: string;
  type: string; // base node type (from /nodes/base-types)
  contract: string; // contract name (dev or user, valid ones offered)
  label: string;
  description: string;
  configLabels: KVRow[]; // config field name -> display label
  bindings: KVRow[]; // binding alias -> kind
  code: string; // user run() snippet; sent as code_submission (ignored for LLM types)
  dev: boolean; // run the snippet un-sandboxed (in-process on the worker)
  // Comma-separated extension lists, parsed to arrays on save. Empty = inherit the
  // base type's claim. Only meaningful for file-capable families.
  supportedFormats: string;
  emittedFormats: string;
};

let rowSeq = 0;
const kv = (k = "", v = ""): KVRow => ({ key: `kv${rowSeq++}`, k, v });
const blankDraft = (): NodeDraft => ({
  name: "",
  type: "",
  contract: "",
  label: "",
  description: "",
  configLabels: [],
  bindings: [],
  code: "",
  dev: false,
  supportedFormats: "",
  emittedFormats: "",
});

// A contract's structure, normalized from either the dev catalog or a fetched
// user contract, for the preview graph. `config` is one schema name or null.
export type PortSchema = { name: string; schema: string };
export type ContractStructure = {
  name: string;
  inputs: PortSchema[];
  outputs: PortSchema[];
  config: string | null;
};

// Starter run() snippet dropped into a fresh code node for the author to fill in.
const STARTER_CODE = "def run(configs=None, run_count=None, **ports):\n    return {}\n";

const recordToRows = (rec: Record<string, string> | null | undefined): KVRow[] =>
  Object.entries(rec ?? {}).map(([k, v]) => kv(k, v));

function detailToDraft(d: NodeDetail): NodeDraft {
  return {
    name: d.name,
    type: d.type,
    contract: d.contract,
    label: d.label ?? "",
    description: d.description ?? "",
    configLabels: recordToRows(d.config_labels),
    bindings: recordToRows(d.binding_kinds),
    code: d.code_submission ?? "",
    dev: d.dev,
    supportedFormats: d.supported_formats?.join(", ") ?? "",
    emittedFormats: d.emitted_formats?.join(", ") ?? "",
  };
}

// "csv, .XLSX" → [".csv", ".xlsx"]: trimmed, lowercased, dot-prefixed, deduped.
// Empty text → null (inherit the base type's claim).
export const parseFormats = (text: string): string[] | null => {
  const parsed = [
    ...new Set(
      text
        .split(",")
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean)
        .map((s) => (s.startsWith(".") ? s : `.${s}`))
        .filter((s) => s.length > 1),
    ),
  ];
  return parsed.length ? parsed : null;
};

// Rows with a non-empty key → an object; blanks and dupes (last wins) dropped.
const rowsToRecord = (rows: KVRow[]): Record<string, string> =>
  Object.fromEntries(rows.filter((r) => r.k.trim()).map((r) => [r.k.trim(), r.v.trim()]));

type NodeStore = {
  list: NodeListItem[]; // the user's nodes
  baseTypes: NodeBaseType[]; // registerable base node types (type dropdown + code gate)
  contractNames: string[]; // valid contracts (dev + user), for the contract dropdown
  devContracts: ContractCatalogEntry[]; // dev contract structures (preview, no fetch)
  userContracts: ContractListItem[]; // user contracts (id+name) → fetch structure by id
  schemaCatalog: SchemaCatalog | null; // all dev+user schemas (preview dependency graph)
  invalidSchemas: string[]; // user schema names that don't build (flagged red in preview)
  contractStructure: ContractStructure | null; // resolved structure of draft.contract
  invalid: Record<string, string[]>; // node name → errors, rebuilt on every refresh

  selectedId: string | null; // node being edited (null when new)
  editing: NodeDetail | null; // loaded detail for selectedId (for valid/errors)
  draft: NodeDraft; // live editable state

  loading: boolean;
  error: string | null;

  // Refetch everything AND revalidate the node list in one shot. Nodes are the
  // downstream leaf (schemas → contracts → nodes), so there's nothing to cascade to.
  refresh: () => Promise<void>;
  selectNew: () => void;
  selectUser: (id: string) => Promise<void>;
  loadContractStructure: (name: string) => Promise<void>;

  setField: (patch: Partial<Pick<NodeDraft, "name" | "type" | "contract" | "label" | "description" | "code" | "dev" | "supportedFormats" | "emittedFormats">>) => void;
  addConfigLabel: () => void;
  setConfigLabel: (key: string, patch: Partial<KVRow>) => void;
  removeConfigLabel: (key: string) => void;
  addBinding: () => void;
  setBinding: (key: string, patch: Partial<KVRow>) => void;
  removeBinding: (key: string) => void;

  save: () => Promise<NodeSaveResponse>;
  remove: (id: string) => Promise<void>;
};

export const useNodeStore = create<NodeStore>((set, get) => ({
  list: [],
  baseTypes: [],
  contractNames: [],
  devContracts: [],
  userContracts: [],
  schemaCatalog: null,
  invalidSchemas: [],
  contractStructure: null,
  invalid: {},
  selectedId: null,
  editing: null,
  draft: blankDraft(),
  loading: false,
  error: null,

  refresh: async () => {
    set({ loading: true, error: null });
    try {
      const [list, baseTypes, devCatalog, userContracts, contractValidation, schemaCatalog, schemaValidation, nodeValidation] =
        await Promise.all([
          listNodes(),
          getNodeBaseTypes(),
          getContractTypes(),
          listContracts(),
          validateContracts(),
          getSchemaTypes(),
          validateSchemas(),
          validateNodes(),
        ]);
      // Offer only contracts that build: every dev contract + user contracts not
      // flagged invalid. A node pointing at a broken contract is itself invalid.
      const badContracts = new Set(Object.keys(contractValidation.invalid));
      const contractNames = [
        ...devCatalog.contracts.map((c) => c.type),
        ...userContracts.map((c) => c.name).filter((n) => !badContracts.has(n)),
      ];
      set({
        list,
        baseTypes,
        contractNames,
        devContracts: devCatalog.contracts,
        userContracts,
        schemaCatalog,
        invalidSchemas: Object.keys(schemaValidation.invalid),
        invalid: nodeValidation.invalid,
        loading: false,
      });
    } catch (e) {
      set({ error: toApiError(e).message, loading: false });
    }
  },

  selectNew: () =>
    set({ selectedId: null, editing: null, draft: blankDraft(), contractStructure: null, error: null }),

  selectUser: async (id) => {
    set({ selectedId: id, error: null });
    try {
      const d = await getNode(id);
      if (get().selectedId === id) set({ editing: d, draft: detailToDraft(d) });
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  // Resolve draft.contract → its structure for the preview graph. Dev contracts
  // are already in memory (devContracts, from the catalog); a user contract needs
  // one getContract(id) fetch. Guarded against a stale set if the pick moves on.
  loadContractStructure: async (name) => {
    // Seed the code editor with a signature-matching run() stub — but only for a
    // fresh, untouched draft of a code node, so we never stomp typed code, an
    // edited node's saved snippet, or an LLM node (which carries no code).
    const seedCode = (structure: ContractStructure) => {
      set({ contractStructure: structure });
      const s = get();
      if (
        s.selectedId === null &&
        s.draft.code.trim() === "" &&
        requiresCode(s.baseTypes, s.draft.type)
      ) {
        set((st) => ({ draft: { ...st.draft, code: STARTER_CODE } }));
      }
    };

    if (!name) {
      set({ contractStructure: null });
      return;
    }
    // Already resolved (e.g. the type was picked after the contract) — re-run the
    // seed against the loaded structure without a redundant refetch.
    const current = get().contractStructure;
    if (current && current.name === name) {
      seedCode(current);
      return;
    }
    const dev = get().devContracts.find((c) => c.type === name);
    if (dev) {
      seedCode({
        name,
        inputs: dev.inputs.map((p) => ({ name: p.name, schema: p.schema })),
        outputs: dev.outputs.map((p) => ({ name: p.name, schema: p.schema })),
        config: dev.config_schema,
      });
      return;
    }
    const user = get().userContracts.find((c) => c.name === name);
    if (!user) {
      set({ contractStructure: null });
      return;
    }
    try {
      const d = await getContract(user.id);
      if (get().draft.contract !== name) return; // selection moved on before the fetch landed
      seedCode({
        name,
        inputs: Object.entries(d.input_ports).map(([n, s]) => ({ name: n, schema: specName(s) })),
        outputs: Object.entries(d.output_slots).map(([n, s]) => ({ name: n, schema: specName(s) })),
        config: d.config_schema,
      });
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  setField: (patch) => set((s) => ({ draft: { ...s.draft, ...patch } })),

  addConfigLabel: () => set((s) => ({ draft: { ...s.draft, configLabels: [...s.draft.configLabels, kv()] } })),
  setConfigLabel: (key, patch) =>
    set((s) => ({
      draft: { ...s.draft, configLabels: s.draft.configLabels.map((r) => (r.key === key ? { ...r, ...patch } : r)) },
    })),
  removeConfigLabel: (key) =>
    set((s) => ({ draft: { ...s.draft, configLabels: s.draft.configLabels.filter((r) => r.key !== key) } })),

  addBinding: () => set((s) => ({ draft: { ...s.draft, bindings: [...s.draft.bindings, kv()] } })),
  setBinding: (key, patch) =>
    set((s) => ({
      draft: { ...s.draft, bindings: s.draft.bindings.map((r) => (r.key === key ? { ...r, ...patch } : r)) },
    })),
  removeBinding: (key) =>
    set((s) => ({ draft: { ...s.draft, bindings: s.draft.bindings.filter((r) => r.key !== key) } })),

  save: async () => {
    const { selectedId, draft } = get();
    const configLabels = rowsToRecord(draft.configLabels);
    const bindings = rowsToRecord(draft.bindings);
    const payload: NodeDefinitionPayload = {
      name: draft.name.trim(),
      type: draft.type,
      contract: draft.contract,
      label: draft.label.trim() || null,
      // description column is NOT NULL server-side, so send "" (never null) when blank.
      description: draft.description.trim(),
      config_labels: Object.keys(configLabels).length ? configLabels : null,
      binding_kinds: Object.keys(bindings).length ? bindings : null,
      // Send the snippet only when the base type needs one; LLM nodes carry no code.
      code_submission: requiresCode(get().baseTypes, draft.type) ? draft.code : null,
      dev: draft.dev,
      supported_formats: parseFormats(draft.supportedFormats),
      emitted_formats: parseFormats(draft.emittedFormats),
    };
    const res = selectedId ? await updateNode(selectedId, payload) : await createNode(payload);
    // Reconcile only this node's flag from its own result (no global scan — that's
    // Validate all). A 2xx-but-invalid save still flags; a now-valid one clears.
    set((s) => {
      const invalid = { ...s.invalid };
      if (res.valid) delete invalid[res.name];
      else invalid[res.name] = res.validation_errors;
      return { invalid };
    });
    await get().refresh();
    await get().selectUser(res.id);
    return res;
  },

  remove: async (id) => {
    const name = get().list.find((l) => l.id === id)?.name;
    await deleteNode(id);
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
  },
}));
