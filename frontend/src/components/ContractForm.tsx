import { useMemo, useState } from "react";
import { toApiError } from "../api/client";
import { useContractStore } from "../store/useContractStore";
import type { PortRow } from "../store/useContractStore";

// Wrapper types the backend accepts (registry.CONTAINERS). "" = no wrapper. Keep
// in sync with the backend; Collection[scalar] is rejected on save.
const CONTAINERS = ["list", "Collection"];

// Reusable schema picker: lists only VALID schemas. A current value that isn't
// valid (deleted/broke since save) stays visible as "(unknown)" so it isn't
// silently coerced. Empty renders a "select schema" placeholder.
function SchemaSelect({
  value,
  options,
  disabled,
  onChange,
}: {
  value: string;
  options: string[];
  disabled?: boolean;
  onChange: (v: string) => void;
}) {
  return (
    <select value={value} disabled={disabled} onChange={(e) => onChange(e.target.value)}>
      <option value="">— select schema —</option>
      {value && !options.includes(value) && <option value={value}>{value} (unknown)</option>}
      {options.map((o) => (
        <option key={o} value={o}>
          {o}
        </option>
      ))}
    </select>
  );
}

export default function ContractForm() {
  const {
    selectedId,
    selectedDev,
    editing,
    draft,
    schemaCatalog,
    invalidSchemas,
    setName,
    addInput,
    addOutput,
    setInput,
    setOutput,
    removeInput,
    removeOutput,
    setConfig,
    save,
    remove,
  } = useContractStore();

  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const readOnly = selectedDev !== null;
  const isEditing = selectedId !== null;
  const saved = editing && editing.id === selectedId ? editing : null;

  // req 1: only VALID schemas are offered — every catalog schema minus the ones
  // that currently don't build. Dev schemas are always valid.
  const validSchemaNames = useMemo(() => {
    const bad = new Set(invalidSchemas);
    return (schemaCatalog?.schemas ?? []).map((s) => s.name).filter((n) => !bad.has(n));
  }, [schemaCatalog, invalidSchemas]);

  const canSave = draft.name.trim().length > 0 && !readOnly && !busy;

  const onSubmit = async () => {
    setBusy(true);
    setFormError(null);
    try {
      await save();
    } catch (e) {
      setFormError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  const onDelete = async () => {
    if (selectedId === null) return;
    if (!confirm(`Delete contract "${draft.name}"?`)) return;
    setBusy(true);
    try {
      await remove(selectedId);
    } catch (e) {
      setFormError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  const title = readOnly ? "Built-in contract" : isEditing ? "Edit contract" : "New contract";

  const portSection = (
    label: string,
    rows: PortRow[],
    setRow: (key: string, patch: Partial<PortRow>) => void,
    removeRow: (key: string) => void,
    addRow: () => void,
    addLabel: string,
  ) => (
    <div className="contract-port-section">
      <div className="schema-fields-title">{label}</div>
      <div className="schema-fields">
        {rows.map((r) => (
          <div key={r.key} className="schema-field-row">
            <input
              className="schema-field-name"
              value={r.name}
              placeholder="port"
              disabled={readOnly}
              onChange={(e) => setRow(r.key, { name: e.target.value })}
            />
            <SchemaSelect
              value={r.schema}
              options={validSchemaNames}
              disabled={readOnly}
              onChange={(v) => setRow(r.key, { schema: v })}
            />
            <select
              className="schema-field-container"
              value={r.container}
              title="Wrap the schema in a container"
              disabled={readOnly}
              onChange={(e) => setRow(r.key, { container: e.target.value })}
            >
              <option value="">—</option>
              {CONTAINERS.map((c) => (
                <option key={c} value={c}>
                  {c}[ ]
                </option>
              ))}
            </select>
            {!readOnly && (
              <button
                type="button"
                className="secondary schema-field-del"
                onClick={() => removeRow(r.key)}
                title="Remove"
              >
                ✕
              </button>
            )}
          </div>
        ))}
        {rows.length === 0 && <div className="muted small">None.</div>}
      </div>
      {!readOnly && (
        <button type="button" className="secondary" onClick={addRow}>
          {addLabel}
        </button>
      )}
    </div>
  );

  return (
    <div className="schema-form">
      <h2 className="palette-title">{title}</h2>

      <label className="field">
        <span>Name</span>
        <input
          value={draft.name}
          disabled={isEditing || readOnly}
          placeholder="e.g. my_processor"
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      {isEditing && !readOnly && (
        <div className="muted small" style={{ marginTop: -4, marginBottom: 8 }}>
          Renaming isn't supported — create a new contract instead.
        </div>
      )}

      {portSection("Input ports", draft.inputs, setInput, removeInput, addInput, "＋ Port")}
      {portSection("Output slots", draft.outputs, setOutput, removeOutput, addOutput, "＋ Slot")}

      <div className="contract-port-section">
        <div className="schema-fields-title">Config schema</div>
        <SchemaSelect
          value={draft.config ?? ""}
          options={validSchemaNames}
          disabled={readOnly}
          onChange={(v) => setConfig(v || null)}
        />
        {!readOnly && <div className="muted small">Leave unset for a contract with no config.</div>}
      </div>

      {!readOnly && (
        <div className="button-row">
          <button type="button" onClick={onSubmit} disabled={!canSave}>
            {isEditing ? "Save changes" : "Create contract"}
          </button>
          {isEditing && (
            <button type="button" className="danger" onClick={onDelete} disabled={busy}>
              Delete
            </button>
          )}
        </div>
      )}

      {formError && <div className="error-banner">{formError}</div>}
      {saved && saved.valid && <div className="schema-ok">✓ Contract is valid.</div>}
      {saved && !saved.valid && (
        <div className="errors">
          <div className="error-title">Stored, but invalid:</div>
          <ul className="error-list">
            {saved.validation_errors.map((msg, i) => (
              <li key={i}>{msg}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
