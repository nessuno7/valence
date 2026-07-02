import { create } from "zustand";
import {
  listDbConnections,
  createDbConnection,
  deleteDbConnection,
} from "../api/client";
import { toApiError } from "../api/client";
import type { DbConnection, DbConnectionCreate } from "../api/types";

// A saved credential, tagged with its binding `kind` so a node slot can filter to
// the connections it accepts. The list endpoint only returns DB connections today,
// so every row is kind "db"; when more kinds land, load() tags each accordingly.
export type SavedBinding = DbConnection & { kind: string };

type BindingsState = {
  connections: SavedBinding[];
  loaded: boolean;
  error: string | null;

  // The bindings menu (distinct from the node Palette) open/closed.
  menuOpen: boolean;
  openMenu: () => void;
  closeMenu: () => void;

  load: () => Promise<void>;
  create: (body: DbConnectionCreate) => Promise<SavedBinding | null>;
  remove: (id: string) => Promise<void>;

  // Connections matching a slot's declared kind (for the node-slot picker).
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
      const rows = await listDbConnections();
      set({ connections: rows.map((r) => ({ ...r, kind: "db" })), loaded: true, error: null });
    } catch (e) {
      set({ error: toApiError(e).message, loaded: true });
    }
  },

  create: async (body) => {
    try {
      const row = await createDbConnection(body);
      const saved: SavedBinding = { ...row, kind: "db" };
      set((s) => ({ connections: [...s.connections, saved], error: null }));
      return saved;
    } catch (e) {
      set({ error: toApiError(e).message });
      return null;
    }
  },

  remove: async (id) => {
    try {
      await deleteDbConnection(id);
      set((s) => ({ connections: s.connections.filter((c) => c.id !== id) }));
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  byKind: (kind) => get().connections.filter((c) => c.kind === kind),
  byId: (id) => get().connections.find((c) => c.id === id),
}));
