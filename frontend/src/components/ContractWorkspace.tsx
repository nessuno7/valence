import { useContractStore } from "../store/useContractStore";
import ContractForm from "./ContractForm";
import ContractGraph from "./ContractGraph";

// Three-pane contract authoring: all contracts (user + built-in dev), the
// create/edit form, and the live role-coloured schema dependency graph.
export default function ContractWorkspace() {
  const list = useContractStore((s) => s.list);
  const devContracts = useContractStore((s) => s.devContracts);
  const selectedId = useContractStore((s) => s.selectedId);
  const selectedDev = useContractStore((s) => s.selectedDev);
  const invalid = useContractStore((s) => s.invalid);
  const validating = useContractStore((s) => s.validating);
  const loading = useContractStore((s) => s.loading);
  const error = useContractStore((s) => s.error);
  const selectNew = useContractStore((s) => s.selectNew);
  const selectUser = useContractStore((s) => s.selectUser);
  const selectDev = useContractStore((s) => s.selectDev);
  const validateAll = useContractStore((s) => s.validateAll);
  const refresh = useContractStore((s) => s.refresh);

  const invalidCount = Object.keys(invalid).length;

  return (
    <div className="schema-workspace">
      <aside className="schema-list-pane">
        <div className="schema-list-head">
          <h2 className="palette-title">Contracts</h2>
          <div className="schema-list-actions">
            <button className="secondary" onClick={() => refresh()} disabled={loading} title="Refresh list">
              ↻
            </button>
            <button className="secondary" onClick={selectNew}>
              + New
            </button>
          </div>
        </div>
        <button className="schema-validate-btn" onClick={() => validateAll()} disabled={validating}>
          {validating ? "Validating…" : "Validate all"}
        </button>
        {invalidCount > 0 && (
          <div className="schema-invalid-count">
            {invalidCount} invalid contract{invalidCount === 1 ? "" : "s"}
          </div>
        )}
        {error && <div className="error-banner">{error}</div>}
        {loading && <div className="muted small">Loading…</div>}

        <div className="schema-list-group">Your contracts</div>
        <ul className="schema-list">
          {list.map((c) => (
            <li key={c.id}>
              <button
                className={`schema-list-item${selectedId === c.id ? " active" : ""}${
                  invalid[c.name] ? " invalid" : ""
                }`}
                onClick={() => selectUser(c.id)}
              >
                {c.name}
              </button>
            </li>
          ))}
          {list.length === 0 && !loading && <li className="muted small">No contracts yet.</li>}
        </ul>

        <div className="schema-list-group">Built-in ⚙</div>
        <ul className="schema-list">
          {devContracts.map((c) => (
            <li key={c.type}>
              <button
                className={`schema-list-item${selectedDev === c.type ? " active" : ""}`}
                onClick={() => selectDev(c.type)}
              >
                {c.type}
              </button>
            </li>
          ))}
          {devContracts.length === 0 && !loading && <li className="muted small">None.</li>}
        </ul>
      </aside>

      <section className="schema-form-pane">
        <ContractForm />
      </section>

      <section className="schema-graph-pane">
        <ContractGraph />
      </section>
    </div>
  );
}
