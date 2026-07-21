import { useSchemaStore } from "../store/useSchemaStore";
import SchemaForm from "./SchemaForm";
import SchemaGraph from "./SchemaGraph";
import { IconRefresh, IconPlus } from "./Icons";

// Three-pane schema authoring: the user's schema list, the create/edit form for
// the selected schema, and a live dependency graph of all schemas (dev + user).
export default function SchemaWorkspace() {
  const list = useSchemaStore((s) => s.list);
  const catalog = useSchemaStore((s) => s.catalog);
  const selectedId = useSchemaStore((s) => s.selectedId);
  const selectedDev = useSchemaStore((s) => s.selectedDev);
  const select = useSchemaStore((s) => s.select);
  const selectDev = useSchemaStore((s) => s.selectDev);
  const loading = useSchemaStore((s) => s.loading);
  const error = useSchemaStore((s) => s.error);
  const invalid = useSchemaStore((s) => s.invalid);
  const validating = useSchemaStore((s) => s.validating);
  const validateAll = useSchemaStore((s) => s.validateAll);
  const refresh = useSchemaStore((s) => s.refresh);

  // Built-in schemas come from the catalog (category "developer"); they're
  // read-only and have no DB row, so they live in a separate group.
  const devSchemas = (catalog?.schemas ?? []).filter((s) => s.category === "developer");

  return (
    <div className="schema-workspace">
      <aside className="schema-list-pane reg--schema">
        <div className="schema-list-head">
          <h2 className="palette-title">Schemas</h2>
          <div className="schema-list-actions">
            <button
              className={`reg-icon-btn${loading ? " spinning" : ""}`}
              onClick={() => refresh()}
              disabled={loading}
              title="Refresh list"
              aria-label="Refresh list"
            >
              <IconRefresh />
            </button>
            <button className="reg-btn-new" onClick={() => select(null)} title="New schema">
              <IconPlus />
              New
            </button>
          </div>
        </div>
        <button
          className="schema-validate-btn"
          onClick={() => validateAll()}
          disabled={validating}
        >
          {validating ? "Validating…" : "Validate all"}
        </button>
        {Object.keys(invalid).length > 0 && (
          <div className="schema-invalid-count">
            {Object.keys(invalid).length} invalid schema{Object.keys(invalid).length === 1 ? "" : "s"}
          </div>
        )}
        {error && <div className="error-banner">{error}</div>}
        {loading && <div className="muted small">Loading…</div>}

        <div className="schema-list-group">Your schemas</div>
        <ul className="schema-list">
          {list.map((s) => (
            <li key={s.id}>
              <button
                className={`schema-list-item${selectedId === s.id ? " active" : ""}${s.name in invalid ? " invalid" : ""}`}
                onClick={() => select(s.id)}
                title={s.name}
              >
                {s.name}
              </button>
            </li>
          ))}
          {list.length === 0 && !loading && (
            <li className="reg-empty">
              <span className="reg-empty-text">No schemas yet.</span>
              <button className="reg-empty-cta" onClick={() => select(null)}>
                <IconPlus />
                Create your first schema
              </button>
            </li>
          )}
        </ul>

        <div className="schema-list-group">Built-in ⚙</div>
        <ul className="schema-list">
          {devSchemas.map((s) => (
            <li key={s.name}>
              <button
                className={`schema-list-item${selectedDev === s.name ? " active" : ""}`}
                onClick={() => selectDev(s.name)}
                title={s.name}
              >
                {s.name}
              </button>
            </li>
          ))}
          {devSchemas.length === 0 && !loading && <li className="reg-empty-note">None.</li>}
        </ul>
      </aside>

      <section className="schema-form-pane">
        <SchemaForm />
      </section>

      <section className="schema-graph-pane">
        <SchemaGraph />
      </section>
    </div>
  );
}
