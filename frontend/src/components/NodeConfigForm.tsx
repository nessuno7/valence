import { getSpec } from "../nodes/catalog";
import { useGraphStore } from "../store/useGraphStore";

export default function NodeConfigForm({ nodeId }: { nodeId: string }) {
  const node = useGraphStore((s) => s.nodes.find((n) => n.id === nodeId));
  const updateNodeConfig = useGraphStore((s) => s.updateNodeConfig);

  if (!node) return <p className="muted">Node not found.</p>;
  const spec = getSpec(node.data.nodeType);
  if (!spec) {
    return (
      <div>
        <p className="muted">Unknown node type: {node.data.nodeType}</p>
      </div>
    );
  }

  return (
    <div>
      <h3 style={{ marginTop: 0 }}>{spec.label}</h3>
      <div className="muted small">
        id: <code>{node.id}</code> · type: <code>{spec.type}</code>
      </div>
      <p className="small">{spec.description}</p>

      <div className="ports-row">
        <div>
          <div className="ports-title">Inputs</div>
          <div>{spec.inputs.length === 0 ? <em className="muted">none</em> : spec.inputs.join(", ")}</div>
        </div>
        <div>
          <div className="ports-title">Outputs</div>
          <div>{spec.outputs.length === 0 ? <em className="muted">none</em> : spec.outputs.join(", ")}</div>
        </div>
      </div>

      {spec.configFields.length === 0 ? (
        <p className="muted small">This node has no configuration.</p>
      ) : (
        <form className="config-form" onSubmit={(e) => e.preventDefault()}>
          {spec.configFields.map((f) => {
            const value = node.data.config[f.name];
            if (f.kind === "int" || f.kind === "float") {
              return (
                <label key={f.name} className="field">
                  <span>{f.label}</span>
                  <input
                    type="number"
                    step={f.kind === "int" ? 1 : "any"}
                    value={value === undefined || value === null ? "" : String(value)}
                    onChange={(e) => {
                      const raw = e.target.value;
                      if (raw === "") {
                        updateNodeConfig(node.id, { [f.name]: undefined });
                        return;
                      }
                      const n = f.kind === "int" ? parseInt(raw, 10) : parseFloat(raw);
                      updateNodeConfig(node.id, { [f.name]: Number.isNaN(n) ? raw : n });
                    }}
                  />
                </label>
              );
            }
            return (
              <label key={f.name} className="field">
                <span>{f.label}</span>
                <input
                  type="text"
                  value={value === undefined || value === null ? "" : String(value)}
                  onChange={(e) => updateNodeConfig(node.id, { [f.name]: e.target.value })}
                />
              </label>
            );
          })}
        </form>
      )}
    </div>
  );
}
