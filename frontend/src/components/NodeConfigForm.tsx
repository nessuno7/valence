import { getSpec, NODE_CATALOG } from "../nodes/catalog";
import { useGraphStore } from "../store/useGraphStore";
import FileUploadField from "./FileUploadField";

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
        id: <code>{node.id}</code> · type: <code>{spec.subgraph_id ? "base_subgraph" : spec.type}</code>
      </div>
      <p className="small">{spec.description}</p>

      {/* ── port schemas: each port name with its field/type breakdown ── */}
      <div className="ports-block">
        <div className="ports-title">Inputs</div>
        {spec.inputs.length === 0 ? (
          <em className="muted small">none</em>
        ) : (
          <ul className="port-list">
            {spec.inputs.map((p) => (
              <li key={`in-${p.name}`}>
                <span className="port-name">{p.name}</span>
                {p.schema ? (
                  <>: <code>{p.schema}</code></>
                ) : p.fields && p.fields.length > 0 ? (
                  <ul className="port-fields">
                    {p.fields.map((f) => (
                      <li key={f.name}>
                        {f.name}: <code>{f.type}</code>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <em className="muted small"> (empty)</em>
                )}
              </li>
            ))}
          </ul>
        )}

        <div className="ports-title" style={{ marginTop: 8 }}>Outputs</div>
        {spec.outputs.length === 0 ? (
          <em className="muted small">none</em>
        ) : (
          <ul className="port-list">
            {spec.outputs.map((p) => (
              <li key={`out-${p.name}`}>
                <span className="port-name">{p.name}</span>
                {p.schema ? (
                  <>: <code>{p.schema}</code></>
                ) : p.fields && p.fields.length > 0 ? (
                  <ul className="port-fields">
                    {p.fields.map((f) => (
                      <li key={f.name}>
                        {f.name}: <code>{f.type}</code>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <em className="muted small"> (empty)</em>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
      {/* ── end port schemas ───────────────────────────────────────── */}

      {spec.fileInput ? (
        <FileUploadField
          nodeId={node.id}
          supportedFormats={spec.supportedFormats ?? []}
          isFolder={spec.category === "folder"}
        />
      ) : spec.configFields.length === 0 ? (
        <p className="muted small">This node has no configuration.</p>
      ) : (
        <form className="config-form" onSubmit={(e) => e.preventDefault()}>
          {spec.configFields.map((f) => {
            const value = node.data.config[f.name];
            // The subgraph_reference node picks which subgraph to run. Render it
            // as a dropdown of the user's subgraphs (from the dynamic catalog —
            // every entry carries subgraph_id + its name as label) instead of a
            // free-text id. All subgraphs are listed regardless of validity.
            if (f.name === "subgraph_id") {
              const current = value === undefined || value === null ? "" : String(value);
              const subgraphs = NODE_CATALOG.filter((s) => s.subgraph_id !== undefined);
              return (
                <label key={f.name} className="field">
                  <span>{f.label}</span>
                  <select
                    value={current}
                    onChange={(e) => updateNodeConfig(node.id, { [f.name]: e.target.value })}
                  >
                    <option value="" disabled>
                      {subgraphs.length === 0 ? "No subgraphs available" : "Select a subgraph…"}
                    </option>
                    {subgraphs.map((s) => (
                      <option key={s.subgraph_id} value={s.subgraph_id!}>
                        {s.label}{s.valid === false ? " (invalid)" : ""}
                      </option>
                    ))}
                  </select>
                </label>
              );
            }
            if (f.kind === "bool") {
              return (
                <label key={f.name} className="field field-check">
                  <input
                    type="checkbox"
                    checked={value === undefined || value === null ? false : Boolean(value)}
                    onChange={(e) => updateNodeConfig(node.id, { [f.name]: e.target.checked })}
                  />
                  <span>{f.label}</span>
                </label>
              );
            }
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
            if (f.kind === "select") {
              const current = value === undefined || value === null ? (f.default ?? "") : String(value);
              return (
                <label key={f.name} className="field">
                  <span>{f.label}</span>
                  <select
                    value={current}
                    onChange={(e) => {
                      const v = e.target.value;
                      // Empty = the field's None / "keep default" state. Clear it
                      // rather than storing "" — a str | None config field (e.g. the
                      // download sink's `format`) means None, not the empty string.
                      updateNodeConfig(node.id, { [f.name]: v === "" ? undefined : v });
                    }}
                  >
                    {f.default === undefined && (
                      // Selectable (not disabled) so an optional select can be reset
                      // back to its unset/None state after a value was chosen.
                      <option value="">— none —</option>
                    )}
                    {f.options.map((opt) => (
                      <option key={opt} value={opt}>{opt}</option>
                    ))}
                  </select>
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
