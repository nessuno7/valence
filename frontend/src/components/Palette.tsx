import { useState } from "react";
import {
  specColor,
  CATEGORY_ORDER,
  NODE_CATALOG,
  loadCatalog,
  type Port,
} from "../nodes/catalog";
import { useGraphStore } from "../store/useGraphStore";

// Inline schema row per port. Compact layout: one line per port, fields
// joined with commas. Sections with no ports render nothing (saves space).
function PortsBlock({ label, ports }: { label: string; ports: Port[] }) {
  if (ports.length === 0) return null;
  return (
    <div className="palette-ports">
      <div className="palette-ports-title">{label}</div>
      {ports.map((p) => (
        <div key={p.name} className="palette-port">
          <span className="palette-port-name">{p.name}</span>
          {p.fields.length > 0 && (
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
          )}
        </div>
      ))}
    </div>
  );
}

export default function Palette() {
  const addNodeOfType = useGraphStore((s) => s.addNodeOfType);
  // NODE_CATALOG / CATEGORY_ORDER are module-level and not reactive. Subscribing to
  // catalogVersion re-renders the palette when the catalog is refetched (e.g. a
  // subgraph was created or deleted).
  const catalogVersion = useGraphStore((s) => s.catalogVersion);
  const bumpCatalogVersion = useGraphStore((s) => s.bumpCatalogVersion);
  const [refreshing, setRefreshing] = useState(false);

  // Refetch the node catalog (conditional GET; a 304 leaves it unchanged) and
  // re-render off the new module state. Same pattern as GraphActions after a save.
  const onRefresh = async () => {
    setRefreshing(true);
    try {
      await loadCatalog();
      bumpCatalogVersion();
    } finally {
      setRefreshing(false);
    }
  };

  return (
    <aside className="palette" data-catalog-version={catalogVersion}>
      <div className="palette-head">
        <h2 className="palette-title">Nodes</h2>
        <button className="secondary" onClick={onRefresh} disabled={refreshing} title="Refresh catalog">
          ↻
        </button>
      </div>
      {CATEGORY_ORDER.map((cat) => (
        <section key={cat} className="palette-section">
          <header className="palette-header">{cat}</header>
          {NODE_CATALOG.filter((n) => n.category === cat).map((spec) => (
            <button
              key={spec.type}
              className="palette-card"
              title={spec.description}
              onClick={() => {
                // drop at a random-ish spot near origin; user can drag after
                const jitter = () => Math.round(Math.random() * 120);
                addNodeOfType(spec.type, { x: 80 + jitter(), y: 80 + jitter() });
              }}
              style={{ borderColor: spec.valid === false ? "#dc2626" : specColor(spec) }}
            >
              {/* Subgraph types are "base_subgraph.{uuid}" — show just the family;
                  the title below shows the subgraph name. */}
              <div className="palette-card-type">{spec.subgraph_id ? "base_subgraph" : spec.type}</div>
              <div className="palette-card-title">{spec.label}</div>
              {spec.valid === false && (
                <div style={{ color: "#dc2626", fontSize: 11, fontWeight: 700, marginTop: 2 }}>
                  ⚠ INVALID — fix in editor before use
                </div>
              )}
              <PortsBlock label="Inputs"  ports={spec.inputs} />
              <PortsBlock label="Outputs" ports={spec.outputs} />
            </button>
          ))}
        </section>
      ))}
    </aside>
  );
}
