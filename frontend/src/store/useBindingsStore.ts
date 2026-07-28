import { create } from "zustand";
import { toApiError } from "../api/client";
import { BINDING_KINDS, KINDS, type BindingKind } from "../bindings/kinds";
import type { CloudService, DbConnection, LangfuseProject, HttpAuth } from "../api/types";

// A saved credential, tagged with its binding `kind` so a node slot / graph picker
// can filter to the ones it accepts. Discriminated on `kind`; each kind carries its
// own read shape. All list/create/remove behaviour lives in the kind registry
// (bindings/kinds.tsx) — this store is now kind-agnostic plumbing.
export type SavedBinding =
  | ({ kind: "db" } & DbConnection)
  | ({ kind: "s3" } & CloudService)
  | ({ kind: "llm" } & LangfuseProject)
  | ({ kind: "http_auth" } & HttpAuth);

type BindingsState = {
  connections: SavedBinding[];
  loaded: boolean;
  error: string | null;

  // The bindings menu (distinct from the node Palette) open/closed.
  menuOpen: boolean;
  openMenu: () => void;
  closeMenu: () => void;

  load: () => Promise<void>;
  // `form` is the raw create-form strings; the kind's registry entry builds the body.
  create: (kind: BindingKind, form: Record<string, string>) => Promise<SavedBinding | null>;
  remove: (id: string, kind: BindingKind) => Promise<void>;

  // Connections matching a slot's declared kind (for the node-slot / graph picker).
  byKind: (kind: string) => SavedBinding[];
  byId: (id: string) => SavedBinding | undefined;
};

export const useBindingsStore = create<BindingsState>((set, get) => ({
  connections: [],
  loaded: false,
  error: null,

  menuOpen: false,
  openMenu: () => set({ menuOpen: true }),
  closeMenu: () => set({ menuOpen: false }),

  load: async () => {
    try {
      // Fan out to every registered kind's list endpoint, tag each row with its kind.
      const lists = await Promise.all(KINDS.map((k) => BINDING_KINDS[k].list()));
      const connections = KINDS.flatMap((k, i) =>
        lists[i].map((r) => ({ kind: k, ...r }) as SavedBinding),
      );
      set({ connections, loaded: true, error: null });
    } catch (e) {
      set({ error: toApiError(e).message, loaded: true });
    }
  },

  create: async (kind, form) => {
    try {
      const read = await BINDING_KINDS[kind].create(form);
      const saved = { kind, ...read } as SavedBinding;
      set((s) => ({ connections: [...s.connections, saved], error: null }));
      return saved;
    } catch (e) {
      set({ error: toApiError(e).message });
      return null;
    }
  },

  remove: async (id, kind) => {
    try {
      await BINDING_KINDS[kind].remove(id);
      set((s) => ({ connections: s.connections.filter((c) => c.id !== id) }));
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  byKind: (kind) => get().connections.filter((c) => c.kind === kind),
  byId: (id) => get().connections.find((c) => c.id === id),
}));
