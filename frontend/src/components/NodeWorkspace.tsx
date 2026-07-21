import { Suspense, lazy, useEffect } from "react";
import { useNodeStore, requiresCode } from "../store/useNodeStore";
import NodeForm from "./NodeForm";
import ContractPreviewGraph from "./ContractPreviewGraph";
import { IconRefresh, IconPlus } from "./Icons";

// Monaco is ~3.8 MB — keep it out of the main bundle and load it only when a
// code-driven node is actually selected.
const NodeCodeEditor = lazy(() => import("./NodeCodeEditor"));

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
  const type = useNodeStore((s) => s.draft.type);
  const baseTypes = useNodeStore((s) => s.baseTypes);
  const loadContractStructure = useNodeStore((s) => s.loadContractStructure);
  const codeNode = requiresCode(baseTypes, type);

  // Resolve the picked contract's structure once here; both the form (config-field
  // dropdown) and the preview graph read it from the store.
  useEffect(() => {
    loadContractStructure(contract);
    // `type` is a dep too: picking the base type after the contract must still
    // trigger the code seed (which is gated on requiresCode(type)).
  }, [contract, type, loadContractStructure]);

  const invalidCount = Object.keys(invalid).length;

  return (
    <div className="node-workspace">
      <aside className="schema-list-pane reg--node">
        <div className="schema-list-head">
          <h2 className="palette-title">Nodes</h2>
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
            <button className="reg-btn-new" onClick={selectNew} title="New node">
              <IconPlus />
              New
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
                title={n.name}
              >
                {n.name}
              </button>
            </li>
          ))}
          {list.length === 0 && !loading && (
            <li className="reg-empty">
              <span className="reg-empty-text">No nodes yet.</span>
              <button className="reg-empty-cta" onClick={selectNew}>
                <IconPlus />
                Create your first node
              </button>
            </li>
          )}
        </ul>
      </aside>

      <section className="schema-form-pane">
        <NodeForm />
      </section>

      <section className="schema-graph-pane">
        {codeNode ? (
          <Suspense fallback={<div className="muted small schema-graph-empty">Loading editor…</div>}>
            <NodeCodeEditor />
          </Suspense>
        ) : (
          <ContractPreviewGraph />
        )}
      </section>
    </div>
  );
}
