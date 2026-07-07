import { create } from "zustand";
import {
  listDbConnections,
  createDbConnection,
  deleteDbConnection,
  listCloudServices,
  createCloudService,
  deleteCloudService,
} from "../api/client";
import { toApiError } from "../api/client";
import type {
  CloudService,
  CloudServiceCreate,
  DbConnection,
  DbConnectionCreate,
} from "../api/types";

// A saved credential, tagged with its binding `kind` so a node slot / graph picker
// can filter to the ones it accepts. Discriminated on `kind` — each kind carries
// its own read shape. Adding a kind = a new arm here + its list/create/delete calls.
export type SavedBinding =
  | ({ kind: "db" } & DbConnection)
  | ({ kind: "s3" } & CloudService);

// Create payloads, keyed by kind. Keeps `create` typed without a giant union.
export type CreateBody = { db: DbConnectionCreate; s3: CloudServiceCreate };

type BindingsState = {
  connections: SavedBinding[];
  loaded: boolean;
  error: string | null;

  // The bindings menu (distinct from the node Palette) open/closed.
  menuOpen: boolean;
  openMenu: () => void;
  closeMenu: () => void;

  load: () => Promise<void>;
  create: <K extends keyof CreateBody>(kind: K, body: CreateBody[K]) => Promise<SavedBinding | null>;
  remove: (id: string, kind: SavedBinding["kind"]) => Promise<void>;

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
      const [dbs, stores] = await Promise.all([listDbConnections(), listCloudServices()]);
      const connections: SavedBinding[] = [
        ...dbs.map((r): SavedBinding => ({ kind: "db", ...r })),
        ...stores.map((r): SavedBinding => ({ kind: "s3", ...r })),
      ];
      set({ connections, loaded: true, error: null });
    } catch (e) {
      set({ error: toApiError(e).message, loaded: true });
    }
  },

  create: async (kind, body) => {
    try {
      const saved: SavedBinding =
        kind === "db"
          ? { kind: "db", ...(await createDbConnection(body as DbConnectionCreate)) }
          : { kind: "s3", ...(await createCloudService(body as CloudServiceCreate)) };
      set((s) => ({ connections: [...s.connections, saved], error: null }));
      return saved;
    } catch (e) {
      set({ error: toApiError(e).message });
      return null;
    }
  },

  remove: async (id, kind) => {
    try {
      if (kind === "db") await deleteDbConnection(id);
      else await deleteCloudService(id);
      set((s) => ({ connections: s.connections.filter((c) => c.id !== id) }));
    } catch (e) {
      set({ error: toApiError(e).message });
    }
  },

  byKind: (kind) => get().connections.filter((c) => c.kind === kind),
  byId: (id) => get().connections.find((c) => c.id === id),
}));
