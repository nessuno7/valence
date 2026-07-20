import { useEffect, useMemo, useState } from "react";
import { toApiError } from "../api/client";
import { useSchemaStore } from "../store/useSchemaStore";
import type { SchemaTypeSpec } from "../api/types";

// The scalar keywords the backend accepts (registry.SCALARS). Model names come
// from the catalog and are appended to the type picker at render time.
const SCALARS = ["str", "int", "float", "bool"];

// The wrapper types the backend accepts (registry.CONTAINERS). "" = no wrapper.
// Keep in sync with the backend; unknown containers are rejected on save.
const CONTAINERS = ["list", "Collection"];

type Row = { key: string; name: string; base: string; container: string };

let rowSeq = 0;
const blankRow = (): Row => ({ key: `r${rowSeq++}`, name: "", base: "str", container: "" });

// spec → row for editing. Records the OUTERMOST container (the form supports one
// level) and unwraps to the innermost base type; deeper nesting collapses to a
// single wrapper, matching what this form can express.
function specToRow(name: string, spec: SchemaTypeSpec): Row {
  let s: SchemaTypeSpec = spec;
  let container = "";
  if (typeof s === "object" && s !== null) {
    container = s.container;
    while (typeof s === "object" && s !== null) s = s.arg;
  }
  return { key: `r${rowSeq++}`, name, base: s, container };
}

function rowToSpec(r: Row): SchemaTypeSpec {
  return r.container ? { container: r.container, arg: r.base } : r.base;
}

export default function SchemaForm() {
  const selectedId = useSchemaStore((s) => s.selectedId);
  const selectedDev = useSchemaStore((s) => s.selectedDev);
  const editing = useSchemaStore((s) => s.editing);
  const catalog = useSchemaStore((s) => s.catalog);
  const save = useSchemaStore((s) => s.save);
  const remove = useSchemaStore((s) => s.remove);

  const [name, setName] = useState("");
  const [rows, setRows] = useState<Row[]>([blankRow()]);
  const [busy, setBusy] = useState(false);
  // Only for the thrown-error path (422 unknown ref / 409 name clash) on a draft
  // that never saved. A saved schema's validity is read from `editing` instead.
  const [formError, setFormError] = useState<string | null>(null);
  const [draftErrors, setDraftErrors] = useState<string[]>([]);

  const isEditing = selectedId !== null;
  const saved = editing && editing.id === selectedId ? editing : null;

  // Sync the form from the selected schema (or blank it for a new draft). Keyed on
  // selectedId + editing so it re-populates when the store finishes loading detail.
  useEffect(() => {
    setFormError(null);
    setDraftErrors([]);
    if (selectedId === null) {
      setName("");
      setRows([blankRow()]);
    } else if (editing && editing.id === selectedId) {
      setName(editing.name);
      const rs = Object.entries(editing.fields).map(([n, sp]) => specToRow(n, sp));
      setRows(rs.length ? rs : [blankRow()]);
    }
  }, [selectedId, editing]);

  // Type picker options: scalars + every schema name in the catalog, minus this
  // schema's own name (a self-reference is always an invalid cycle).
  const typeOptions = useMemo(() => {
    const models = (catalog?.schemas ?? []).map((s) => s.name).filter((n) => n !== name);
    return [...SCALARS, ...models];
  }, [catalog, name]);

  const namedRows = rows.filter((r) => r.name.trim());
  const canSave = name.trim().length > 0 && namedRows.length > 0 && !busy;

  const setRow = (key: string, patch: Partial<Row>) =>
    setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));
  const addRow = () => setRows((rs) => [...rs, blankRow()]);
  const removeRow = (key: string) =>
    setRows((rs) => (rs.length > 1 ? rs.filter((r) => r.key !== key) : rs));

  const onSubmit = async () => {
    setBusy(true);
    setFormError(null);
    setDraftErrors([]);
    try {
      const fields: Record<string, SchemaTypeSpec> = {};
      for (const r of namedRows) fields[r.name.trim()] = rowToSpec(r);
      // On success the store re-selects the saved schema; its validity is then
      // shown from `saved` (editing). Nothing more to set here.
      await save({ name: name.trim(), fields });
    } catch (e) {
      const err = toApiError(e);
      setFormError(err.message);
      if (err.validation_errors) setDraftErrors(err.validation_errors);
    } finally {
      setBusy(false);
    }
  };

  const onDelete = async () => {
    if (selectedId === null) return;
    if (!confirm(`Delete schema "${name}"?`)) return;
    setBusy(true);
    try {
      await remove(selectedId);
    } catch (e) {
      setFormError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  };

  // Built-in schema: read-only. Fields come straight from the catalog (rendered
  // display strings like "list[IntBox]") — nothing here is editable.
  if (selectedDev !== null) {
    const entry = (catalog?.schemas ?? []).find((s) => s.name === selectedDev);
    return (
      <div className="schema-form">
        <h2 className="palette-title">Built-in schema</h2>
        <label className="field">
          <span>Name</span>
          <input value={selectedDev} disabled />
        </label>
        <div className="schema-fields-title">Fields</div>
        <div className="schema-fields">
          {(entry?.fields ?? []).map((f) => (
            <div key={f.name} className="schema-field-row">
              <input className="schema-field-name" value={f.name} disabled />
              <input value={f.type} disabled />
            </div>
          ))}
          {entry && entry.fields.length === 0 && <div className="muted small">No fields.</div>}
        </div>
        <div className="muted small" style={{ marginTop: 8 }}>
          Built-in schemas are provided by the platform and can't be edited.
        </div>
      </div>
    );
  }

  return (
    <div className="schema-form">
      <h2 className="palette-title">{isEditing ? "Edit schema" : "New schema"}</h2>

      <label className="field">
        <span>Name</span>
        <input
          value={name}
          disabled={isEditing}
          placeholder="e.g. OrderLine"
          onChange={(e) => setName(e.target.value)}
        />
      </label>
      {isEditing && (
        <div className="muted small" style={{ marginTop: -4, marginBottom: 8 }}>
          Renaming isn't supported — create a new schema instead.
        </div>
      )}

      <div className="schema-fields-title">Fields</div>
      <div className="schema-fields">
        {rows.map((r) => (
          <div key={r.key} className="schema-field-row">
            <input
              className="schema-field-name"
              value={r.name}
              placeholder="field"
              onChange={(e) => setRow(r.key, { name: e.target.value })}
            />
            <select value={r.base} onChange={(e) => setRow(r.key, { base: e.target.value })}>
              {/* A reference to a type that no longer exists (deleted/renamed) has
                  no matching option; keep it selected + visible so it isn't
                  silently coerced to another type on save. */}
              {!typeOptions.includes(r.base) && (
                <option value={r.base}>{r.base} (unknown)</option>
              )}
              {typeOptions.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <select
              className="schema-field-container"
              value={r.container}
              title="Wrap the type in a container"
              onChange={(e) => setRow(r.key, { container: e.target.value })}
            >
              <option value="">—</option>
              {CONTAINERS.map((c) => (
                <option key={c} value={c}>
                  {c}[ ]
                </option>
              ))}
            </select>
            <button
              type="button"
              className="secondary schema-field-del"
              disabled={rows.length <= 1}
              onClick={() => removeRow(r.key)}
              title="Remove field"
            >
              ✕
            </button>
          </div>
        ))}
      </div>

      <div className="button-row">
        <button type="button" className="secondary" onClick={addRow}>
          + Field
        </button>
        <button type="button" onClick={onSubmit} disabled={!canSave}>
          {isEditing ? "Save changes" : "Create schema"}
        </button>
        {isEditing && (
          <button type="button" className="danger" onClick={onDelete} disabled={busy}>
            Delete
          </button>
        )}
      </div>

      {formError && <div className="error-banner">{formError}</div>}
      {draftErrors.length > 0 && (
        <div className="errors">
          <div className="error-title">Not saved — fix these:</div>
          <ul className="error-list">
            {draftErrors.map((msg, i) => (
              <li key={i}>{msg}</li>
            ))}
          </ul>
        </div>
      )}
      {saved && saved.valid && <div className="schema-ok">✓ Schema is valid.</div>}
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
