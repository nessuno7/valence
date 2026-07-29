import { useMemo, useState } from "react";
import { toApiError } from "../api/client";
import { useNodeStore } from "../store/useNodeStore";
import type { KVRow } from "../store/useNodeStore";
import { KINDS } from "../bindings/kinds";

// Strip container wrappers ("Collection[Foo]" → "Foo") to the base schema name.
function baseType(display: string): string {
  let t = display.trim();
  let m: RegExpMatchArray | null;
  while ((m = t.match(/^\w+\[(.*)\]$/))) t = m[1].trim();
  return t;
}

// A key/value editor block (config labels, binding slots). `valueControl` renders
// the value cell — a free text input, or a <select> for binding kinds.
function KVSection({
  title,
  rows,
  keyPlaceholder,
  add,
  addLabel,
  set,
  remove,
  hint,
  valueControl,
  keyControl,
}: {
  title: string;
  rows: KVRow[];
  keyPlaceholder: string;
  add: () => void;
  addLabel: string;
  set: (key: string, patch: Partial<KVRow>) => void;
  remove: (key: string) => void;
  hint?: string;
  valueControl: (r: KVRow) => React.ReactNode;
  keyControl?: (r: KVRow) => React.ReactNode; // custom key cell (e.g. a dropdown); defaults to a text input
}) {
  return (
    <div className="contract-port-section">
      <div className="schema-fields-title">{title}</div>
      <div className="schema-fields">
        {rows.map((r) => (
          <div key={r.key} className="schema-field-row">
            {keyControl ? (
              keyControl(r)
            ) : (
              <input
                className="schema-field-name"
                value={r.k}
                placeholder={keyPlaceholder}
                onChange={(e) => set(r.key, { k: e.target.value })}
              />
            )}
            {valueControl(r)}
            <button
              type="button"
              className="secondary schema-field-del"
              onClick={() => remove(r.key)}
              title="Remove"
            >
              ✕
            </button>
          </div>
        ))}
        {rows.length === 0 && <div className="muted small">None.</div>}
      </div>
      {hint && <div className="muted small">{hint}</div>}
      <button type="button" className="secondary" onClick={add}>
        {addLabel}
      </button>
    </div>
  );
}

export default function NodeForm() {
  const {
    selectedId,
    editing,
    draft,
    baseTypes,
    contractNames,
    contractStructure,
    schemaCatalog,
    setField,
    addConfigLabel,
    setConfigLabel,
    removeConfigLabel,
    addBinding,
    setBinding,
    removeBinding,
    save,
    remove,
  } = useNodeStore();

  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const isEditing = selectedId !== null;
  const saved = editing && editing.id === selectedId ? editing : null;

  // Field names of the selected contract's config schema — the config-label keys.
  // Empty when the contract has no config schema (or its structure isn't loaded yet).
  const configFieldNames = useMemo(() => {
    const cfg = contractStructure?.config;
    if (!cfg || contractStructure?.name !== draft.contract) return [];
    const entry = schemaCatalog?.schemas.find((s) => s.name === baseType(cfg));
    return entry ? entry.fields.map((f) => f.name) : [];
  }, [contractStructure, schemaCatalog, draft.contract]);

  const canSave =
    draft.name.trim().length > 0 && draft.type.length > 0 && draft.contract.length > 0 && !busy;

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
    if (!confirm(`Delete node "${draft.name}"?`)) return;
    setBusy(true);
    try {
      await remove(selectedId);
    } catch (e) {
      setFormError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="schema-form">
      <h2 className="palette-title">{isEditing ? "Edit node" : "New node"}</h2>

      <label className="field">
        <span>Name</span>
        <input
          value={draft.name}
          disabled={isEditing}
          placeholder="e.g. my_summarizer"
          onChange={(e) => setField({ name: e.target.value })}
        />
      </label>
      {isEditing && (
        <div className="muted small" style={{ marginTop: -4, marginBottom: 8 }}>
          Renaming isn't supported — create a new node instead.
        </div>
      )}

      <label className="field">
        <span>Base type</span>
        <select value={draft.type} onChange={(e) => setField({ type: e.target.value })}>
          <option value="">— select base type —</option>
          {draft.type && !baseTypes.some((b) => b.type === draft.type) && (
            <option value={draft.type}>{draft.type} (unknown)</option>
          )}
          {baseTypes.map((b) => (
            <option key={b.type} value={b.type}>
              {b.type}
            </option>
          ))}
        </select>
      </label>

      <label className="field">
        <span>Contract</span>
        <select value={draft.contract} onChange={(e) => setField({ contract: e.target.value })}>
          <option value="">— select contract —</option>
          {draft.contract && !contractNames.includes(draft.contract) && (
            <option value={draft.contract}>{draft.contract} (unknown)</option>
          )}
          {contractNames.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
        </select>
      </label>

      <label className="field">
        <span>Label (optional)</span>
        <input
          value={draft.label}
          placeholder="Human title — defaults to the base type"
          onChange={(e) => setField({ label: e.target.value })}
        />
      </label>

      <label className="field">
        <span>Description (optional)</span>
        <textarea
          value={draft.description}
          rows={2}
          placeholder="One-line summary shown in the palette"
          onChange={(e) => setField({ description: e.target.value })}
        />
      </label>

      <KVSection
        title="Config labels"
        rows={draft.configLabels}
        keyPlaceholder="config field"
        add={addConfigLabel}
        addLabel="＋ Label"
        set={setConfigLabel}
        remove={removeConfigLabel}
        hint={
          configFieldNames.length
            ? "Optional: nicer labels for the contract's config fields (field → label)."
            : "The selected contract has no config schema."
        }
        keyControl={(r) => (
          <select value={r.k} onChange={(e) => setConfigLabel(r.key, { k: e.target.value })}>
            <option value="">— config field —</option>
            {r.k && !configFieldNames.includes(r.k) && <option value={r.k}>{r.k} (unknown)</option>}
            {configFieldNames.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
        )}
        valueControl={(r) => (
          <input
            className="schema-field-name"
            value={r.v}
            placeholder="display label"
            onChange={(e) => setConfigLabel(r.key, { v: e.target.value })}
          />
        )}
      />

      <KVSection
        title="Binding slots"
        rows={draft.bindings}
        keyPlaceholder="alias"
        add={addBinding}
        addLabel="＋ Binding"
        set={setBinding}
        remove={removeBinding}
        hint="Optional: named resource slots the node consumes (alias → kind)."
        valueControl={(r) => (
          <select value={r.v} onChange={(e) => setBinding(r.key, { v: e.target.value })}>
            <option value="">— kind —</option>
            {r.v && !KINDS.includes(r.v as (typeof KINDS)[number]) && (
              <option value={r.v}>{r.v} (unknown)</option>
            )}
            {KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        )}
      />

      <label className="field">
        <span>Supported file formats (optional)</span>
        <input
          value={draft.supportedFormats}
          placeholder=".csv, .xlsx — extensions accepted on file inputs; empty = base type default"
          onChange={(e) => setField({ supportedFormats: e.target.value })}
        />
      </label>

      <label className="field">
        <span>Emitted file formats (optional)</span>
        <input
          value={draft.emittedFormats}
          placeholder=".csv — extensions this node may emit on file outputs; empty = base type default"
          onChange={(e) => setField({ emittedFormats: e.target.value })}
        />
      </label>
      <div className="muted small" style={{ marginTop: -4, marginBottom: 8 }}>
        Only meaningful for file-capable base types (FileInput, FolderInput, FileProcessor, Llm…).
      </div>

      <label className="field" style={{ flexDirection: "row", alignItems: "center", gap: 8 }}>
        <input
          type="checkbox"
          checked={draft.dev}
          onChange={(e) => setField({ dev: e.target.checked })}
        />
        <span>Dev mode — run code un-sandboxed (in-process on the worker, no isolation)</span>
      </label>

      <div className="button-row">
        <button type="button" onClick={onSubmit} disabled={!canSave}>
          {isEditing ? "Save changes" : "Create node"}
        </button>
        {isEditing && (
          <button type="button" className="danger" onClick={onDelete} disabled={busy}>
            Delete
          </button>
        )}
      </div>

      {formError && <div className="error-banner">{formError}</div>}
      {saved && saved.valid && <div className="schema-ok">✓ Node is valid.</div>}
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
