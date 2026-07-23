import { useEffect, useState } from "react";
import { provideInput, toApiError } from "../api/client";
import { getSpec, type ConfigField } from "../nodes/catalog";
import { useGraphStore } from "../store/useGraphStore";

// Centered modal that collects a user-input node's runtime config and signals
// it to the running workflow. Fields come from the node's catalog spec, so the
// form always matches the backend config schema. On a bad value we warn and
// keep the form open for another attempt (the backend also re-validates).
export default function InputModal() {
  const nodeId = useGraphStore((s) => s.inputModalNodeId);
  const node = useGraphStore((s) => s.nodes.find((n) => n.id === nodeId));
  const entry = useGraphStore((s) => (nodeId ? s.run.awaitingInput[nodeId] : undefined));
  const workflowId = useGraphStore((s) => s.run.workflowId);
  const closeInputModal = useGraphStore((s) => s.closeInputModal);
  const clearSelection = useGraphStore((s) => s.clearSelection);
  const setApiError = useGraphStore((s) => s.setApiError);

  // The upstream payload to display (empty for triggers).
  const incoming = entry?.incoming;
  // The last submission the backend refused, echoed back so the user can see what
  // they got wrong. Absent until a submission is rejected.
  const rejected = entry?.rejected;
  // Build the form from the AWAITING node's type, not the canvas node's: when the
  // node lives inside a subgraph the clicked (grey) node is the subgraph wrapper —
  // which has no config fields — while entry.node_type is the inner user node.
  // entry is absent only on a stale render; fall back to the canvas node's type.
  const formType = entry?.node_type ?? node?.data.nodeType;
  const spec = formType ? getSpec(formType) : undefined;

  const [values, setValues] = useState<Record<string, string>>({});
  const [warning, setWarning] = useState<string | null>(null);

  // Seed the form from the node's current config whenever a new node's modal opens.
  useEffect(() => {
    if (!node || !spec) return;
    const seed: Record<string, string> = {};
    for (const f of spec.configFields) {
      const cur = node.data.config[f.name];
      seed[f.name] = cur === undefined || cur === null ? "" : String(cur);
    }
    setValues(seed);
    setWarning(null);
  }, [nodeId]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!nodeId || !node || !spec) return null;

  // Coerce + validate each field against its declared kind. Returns the typed
  // payload, or an error string describing the first problem.
  function buildPayload(): { value: Record<string, unknown> } | { error: string } {
    const value: Record<string, unknown> = {};
    for (const f of spec!.configFields) {
      const raw = (values[f.name] ?? "").trim();
      if (f.kind === "int" || f.kind === "float") {
        if (raw === "") return { error: `"${f.label}" is required.` };
        const n = f.kind === "int" ? Number(raw) : parseFloat(raw);
        if (!Number.isFinite(n)) return { error: `"${f.label}" must be a number.` };
        if (f.kind === "int" && !Number.isInteger(n)) return { error: `"${f.label}" must be a whole number.` };
        value[f.name] = n;
      } else {
        value[f.name] = values[f.name] ?? "";
      }
    }
    return { value };
  }

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setWarning(null);
    const result = buildPayload();
    if ("error" in result) {
      setWarning(result.error);
      return;
    }
    if (!workflowId) {
      setWarning("No active run.");
      return;
    }
    // Close immediately so the UI never blocks on the network round-trip. The
    // request is fired in the background; if the backend rejects the value the
    // node stays grey and the user can click it to try again.
    closeInputModal();
    // Deselect the node too: clearing the React Flow selection is what flushes
    // the canvas re-render (otherwise it sits stale until the next click-away).
    clearSelection();
    provideInput(workflowId, nodeId, result.value).catch((err) => {
      setApiError(toApiError(err).message);
    });
  };

  const incomingIsEmpty = !incoming || Object.keys(incoming).length === 0;

  return (
    <div className="modal-overlay" onClick={closeInputModal}>
      <div className="modal-card" onClick={(e) => e.stopPropagation()}>
        <h3 className="modal-title">{spec.label}</h3>

        {/* Upstream payload that arrived at this node (empty for triggers). */}
        <div className="modal-incoming">
          <div className="modal-incoming-title">Incoming input</div>
          {incomingIsEmpty ? (
            <em className="small muted">none (trigger node)</em>
          ) : (
            <pre className="modal-incoming-body">{JSON.stringify(incoming, null, 2)}</pre>
          )}
        </div>

        {/* The last submission the backend refused (shown only after a rejection). */}
        {rejected && (
          <div className="modal-incoming">
            <div className="modal-incoming-title">Last rejected input</div>
            <pre className="modal-incoming-body">{JSON.stringify(rejected, null, 2)}</pre>
          </div>
        )}

        <p className="small muted">Fill the fields and submit.</p>

        {warning && (
          <div className="error-banner" role="alert">
            ⚠ {warning}
          </div>
        )}

        <form className="config-form" onSubmit={handleSubmit}>
          {spec.configFields.map((f: ConfigField) => (
            <label key={f.name} className="field">
              <span>{f.label}</span>
              <input
                type={f.kind === "int" || f.kind === "float" ? "number" : "text"}
                step={f.kind === "int" ? 1 : f.kind === "float" ? "any" : undefined}
                value={values[f.name] ?? ""}
                autoFocus={spec.configFields[0]?.name === f.name}
                onChange={(e) => setValues((v) => ({ ...v, [f.name]: e.target.value }))}
              />
            </label>
          ))}

          <div className="button-row" style={{ marginTop: 4 }}>
            <button type="submit">Submit</button>
            <button type="button" className="secondary" onClick={closeInputModal}>
              Cancel
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
