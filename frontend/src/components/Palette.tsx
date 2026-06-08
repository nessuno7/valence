import { CATEGORY_COLORS, CATEGORY_ORDER, NODE_CATALOG, type Category } from "../nodes/catalog";
import { useGraphStore } from "../store/useGraphStore";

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
              <div className="palette-card-title">{spec.label}</div>
              <div className="palette-card-meta">
                in: {spec.inputs.map((p) => p.name).join(", ") || "—"} · out:{" "}
                {spec.outputs.map((p) => p.name).join(", ") || "—"}
              </div>
            </button>
          ))}
        </section>
      ))}
    </aside>
  );
}
