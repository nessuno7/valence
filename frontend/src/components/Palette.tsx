import {
  CATEGORY_COLORS,
  CATEGORY_ORDER,
  NODE_CATALOG,
  type Category,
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

  return (
    <aside className="palette">
      <h2 className="palette-title">Nodes</h2>
      {CATEGORY_ORDER.map((cat) => (
        <section key={cat} className="palette-section">
          <header
            className="palette-header"
            style={{ color: CATEGORY_COLORS[cat as Category] }}
          >
            {cat}
          </header>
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
              style={{ borderColor: CATEGORY_COLORS[cat as Category] }}
            >
              <div className="palette-card-type">{spec.type}</div>
              <div className="palette-card-title">{spec.label}</div>
              <PortsBlock label="Inputs"  ports={spec.inputs} />
              <PortsBlock label="Outputs" ports={spec.outputs} />
            </button>
          ))}
        </section>
      ))}
    </aside>
  );
}
