import { useEffect } from "react";
import { useNodeStore } from "../store/useNodeStore";
import NodeForm from "./NodeForm";
import ContractPreviewGraph from "./ContractPreviewGraph";

// Two-pane node authoring: the user's nodes on the left, the create/edit form on
// the right. Mirrors ContractWorkspace, minus the dependency graph (nodes have none).
export default function NodeWorkspace() {
  const list = useNodeStore((s) => s.list);
  const selectedId = useNodeStore((s) => s.selectedId);
  const invalid = useNodeStore((s) => s.invalid);
  const validating = useNodeStore((s) => s.validating);
  const loading = useNodeStore((s) => s.loading);
  const error = useNodeStore((s) => s.error);
  const selectNew = useNodeStore((s) => s.selectNew);
  const selectUser = useNodeStore((s) => s.selectUser);
  const validateAll = useNodeStore((s) => s.validateAll);
  const refresh = useNodeStore((s) => s.refresh);
  const contract = useNodeStore((s) => s.draft.contract);
  const loadContractStructure = useNodeStore((s) => s.loadContractStructure);

  // Resolve the picked contract's structure once here; both the form (config-field
  // dropdown) and the preview graph read it from the store.
  useEffect(() => {
    loadContractStructure(contract);
  }, [contract, loadContractStructure]);

  const invalidCount = Object.keys(invalid).length;

  return (
    <div className="node-workspace">
      <aside className="schema-list-pane">
        <div className="schema-list-head">
          <h2 className="palette-title">Nodes</h2>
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
            {invalidCount} invalid node{invalidCount === 1 ? "" : "s"}
          </div>
        )}
        {error && <div className="error-banner">{error}</div>}
        {loading && <div className="muted small">Loading…</div>}

        <div className="schema-list-group">Your nodes</div>
        <ul className="schema-list">
          {list.map((n) => (
            <li key={n.id}>
              <button
                className={`schema-list-item${selectedId === n.id ? " active" : ""}${
                  invalid[n.name] ? " invalid" : ""
                }`}
                onClick={() => selectUser(n.id)}
              >
                {n.name}
              </button>
            </li>
          ))}
          {list.length === 0 && !loading && <li className="muted small">No nodes yet.</li>}
        </ul>
      </aside>

      <section className="schema-form-pane">
        <NodeForm />
      </section>

      <section className="schema-graph-pane">
        <ContractPreviewGraph />
      </section>
    </div>
  );
}
