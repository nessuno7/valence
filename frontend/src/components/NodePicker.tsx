import { useEffect, useState } from "react";
import { useReactFlow } from "@xyflow/react";
import {
  specColor,
  CATEGORY_ORDER,
  NODE_CATALOG,
  SCHEMA_CATALOG,
  loadCatalog,
  type Port,
} from "../nodes/catalog";
import { realSchemaName } from "../lib/schemaTypes";
import { useGraphStore } from "../store/useGraphStore";

// Inline schema row per port. Compact layout: one line per port, fields joined
// with commas. Sections with no ports render nothing (saves space).
function PortsBlock({ label, ports }: { label: string; ports: Port[] }) {
  if (ports.length === 0) return null;
  return (
    <div className="palette-ports">
      <div className="palette-ports-title">{label}</div>
      {ports.map((p) => (
        <div key={p.name} className="palette-port">
          <span className="palette-port-name">{p.name}</span>
          {p.schema ? (
            <>
              {": "}
              <code>{realSchemaName(p.schema, SCHEMA_CATALOG.current)}</code>
            </>
          ) : p.fields && p.fields.length > 0 ? (
            <>
              {" — "}
              <span className="palette-port-fields">
                {p.fields.map((f, i) => (
                  <span key={f.name}>
                    {i > 0 && ", "}
                    {f.name}: <code>{f.type}</code>
                  </span>
                ))}
              </span>
            </>
          ) : null}
        </div>
      ))}
    </div>
  );
}

// Full-canvas node picker: opened from the header's "Add node" button. Renders
// every catalog node grouped by category (four cards wide), with a name search
// that narrows the scrollable set. Clicking a card drops the node onto the
// canvas near the viewport centre and closes the picker.
export default function NodePicker({ onClose }: { onClose: () => void }) {
  const addNodeOfType = useGraphStore((s) => s.addNodeOfType);
  // NODE_CATALOG / CATEGORY_ORDER are module-level and not reactive. Subscribing to
  // catalogVersion re-renders when the catalog is refetched (e.g. a subgraph was
  // created or deleted). Same pattern the old Palette used.
  const catalogVersion = useGraphStore((s) => s.catalogVersion);
  const bumpCatalogVersion = useGraphStore((s) => s.bumpCatalogVersion);
  const { screenToFlowPosition } = useReactFlow();
  const [query, setQuery] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  // Escape closes, matching the app's other modals.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Refetch the node catalog (conditional GET; a 304 leaves it unchanged) and
  // re-render off the new module state.
  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await loadCatalog();
      bumpCatalogVersion();
    } finally {
      setRefreshing(false);
    }
  };

  const add = (type: string) => {
    // Drop near the middle of the current viewport, with a little jitter so
    // repeated adds don't stack exactly.
    const jitter = () => Math.round((Math.random() - 0.5) * 80);
    const position = screenToFlowPosition({
      x: window.innerWidth / 2 + jitter(),
      y: window.innerHeight / 2 + jitter(),
    });
    addNodeOfType(type, position);
    onClose();
  };

  const q = query.trim().toLowerCase();
  const matches = (label: string, type: string) =>
    !q || label.toLowerCase().includes(q) || type.toLowerCase().includes(q);

  // Group the (filtered) catalog by category, preserving CATEGORY_ORDER and
  // dropping categories left empty by the search. Invalid nodes (valid === false)
  // are omitted entirely — they only appear in the user-node editor palette, where
  // they can be fixed; a graph must never wire one in.
  const groups = CATEGORY_ORDER.map((cat) => ({
    cat,
    specs: NODE_CATALOG.filter(
      (n) => n.category === cat && n.valid !== false && matches(n.label, n.type),
    ),
  })).filter((g) => g.specs.length > 0);

  return (
    <div className="np-overlay" onClick={onClose}>
      <div
        className="np-modal"
        onClick={(e) => e.stopPropagation()}
        data-catalog-version={catalogVersion}
      >
        <div className="np-head">
          <h2 className="np-title">Add node</h2>
          <input
            className="np-search"
            autoFocus
            placeholder="Search nodes by name…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button className="secondary" onClick={onRefresh} disabled={refreshing} title="Refresh catalog">
            ↻
          </button>
          <button className="secondary" onClick={onClose} title="Close (Esc)">
            ✕
          </button>
        </div>

        <div className="np-body">
          {groups.length === 0 ? (
            <div className="muted small np-empty">No nodes match "{query}".</div>
          ) : (
            groups.map(({ cat, specs }) => (
              <section key={cat} className="np-section">
                <header className="palette-header">{cat}</header>
                <div className="np-grid">
                  {specs.map((spec) => (
                    <button
                      key={spec.type}
                      className="palette-card"
                      title={spec.description}
                      onClick={() => add(spec.type)}
                      style={{ borderColor: specColor(spec) }}
                    >
                      {/* Subgraph types are "base_subgraph.{uuid}" — show just the
                          family; the title below shows the subgraph name. */}
                      <div className="palette-card-type">
                        {spec.subgraph_id ? "base_subgraph" : spec.type}
                      </div>
                      <div className="palette-card-title">{spec.label}</div>
                      <PortsBlock label="Inputs" ports={spec.inputs} />
                      <PortsBlock label="Outputs" ports={spec.outputs} />
                    </button>
                  ))}
                </div>
              </section>
            ))
          )}
        </div>
      </div>
    </div>
  );
}
