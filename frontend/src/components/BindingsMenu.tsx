import { useEffect, useState } from "react";
import { useBindingsStore } from "../store/useBindingsStore";
import type { DbConnectionCreate, Dialect } from "../api/types";

// ── Per-kind create form definitions ───────────────────────────────
// One entry per binding kind. Adding a kind = adding an entry here (+ a backend
// resolver). Only "db" exists today. `fields` drives the dynamic form the user
// fills after picking the kind.
type FieldDef = {
  name: string;
  label: string;
  type: "text" | "password" | "number" | "select";
  options?: string[];
  required?: boolean;
  placeholder?: string;
};

const DIALECTS: Dialect[] = ["postgresql", "mysql", "mssql", "sqlite"];

const KIND_FORMS: Record<string, { label: string; fields: FieldDef[] }> = {
  db: {
    label: "Database",
    fields: [
      { name: "name", label: "Name", type: "text", required: true, placeholder: "Sales Prod" },
      { name: "dialect", label: "Dialect", type: "select", options: DIALECTS, required: true },
      { name: "host", label: "Host", type: "text", required: true, placeholder: "db.example.com" },
      { name: "port", label: "Port", type: "number", placeholder: "(driver default)" },
      { name: "database", label: "Database", type: "text", required: true },
      { name: "username", label: "Username", type: "text", required: true },
      { name: "password", label: "Password", type: "password", required: true },
    ],
  },
};

const KINDS = Object.keys(KIND_FORMS);

type Step = { view: "list" } | { view: "pick-kind" } | { view: "form"; kind: string };

export default function BindingsMenu() {
  const menuOpen = useBindingsStore((s) => s.menuOpen);
  const closeMenu = useBindingsStore((s) => s.closeMenu);
  const connections = useBindingsStore((s) => s.connections);
  const loaded = useBindingsStore((s) => s.loaded);
  const error = useBindingsStore((s) => s.error);
  const load = useBindingsStore((s) => s.load);
  const create = useBindingsStore((s) => s.create);
  const remove = useBindingsStore((s) => s.remove);

  const [step, setStep] = useState<Step>({ view: "list" });
  const [form, setForm] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  // Load the connection list the first time the menu opens.
  useEffect(() => {
    if (menuOpen && !loaded) void load();
  }, [menuOpen, loaded, load]);

  // Reset to the list view each time the menu is (re)opened.
  useEffect(() => {
    if (menuOpen) {
      setStep({ view: "list" });
      setForm({});
      setFormError(null);
    }
  }, [menuOpen]);

  if (!menuOpen) return null;

  const startForm = (kind: string) => {
    // Seed selects with their first option so the control isn't blank.
    const seed: Record<string, string> = {};
    for (const f of KIND_FORMS[kind].fields) {
      if (f.type === "select" && f.options?.length) seed[f.name] = f.options[0];
    }
    setForm(seed);
    setFormError(null);
    setStep({ view: "form", kind });
  };

  const submit = async (kind: string) => {
    const def = KIND_FORMS[kind];
    for (const f of def.fields) {
      if (f.required && !form[f.name]?.trim()) {
        setFormError(`${f.label} is required`);
        return;
      }
    }
    setSaving(true);
    setFormError(null);
    // Only "db" exists; build its typed payload from the form strings.
    const body: DbConnectionCreate = {
      name: form.name.trim(),
      dialect: form.dialect as Dialect,
      host: form.host.trim(),
      database: form.database.trim(),
      username: form.username.trim(),
      password: form.password,
      port: form.port?.trim() ? Number(form.port) : null,
    };
    const saved = await create(body);
    setSaving(false);
    if (saved) setStep({ view: "list" });
    else setFormError(useBindingsStore.getState().error ?? "Failed to save");
  };

  return (
    <div className="bindings-overlay" onClick={closeMenu}>
      <div className="bindings-modal" onClick={(e) => e.stopPropagation()}>
        <header className="bindings-head">
          <h2>Bindings</h2>
          <button type="button" className="bindings-close" onClick={closeMenu}>×</button>
        </header>

        {error && step.view === "list" && <div className="bindings-error">{error}</div>}

        {step.view === "list" && (
          <div className="bindings-body">
            {!loaded ? (
              <div className="bindings-empty">Loading…</div>
            ) : connections.length === 0 ? (
              <div className="bindings-empty">No bindings yet.</div>
            ) : (
              <ul className="bindings-list">
                {connections.map((c) => (
                  <li key={c.id} className="bindings-row">
                    <div className="bindings-row-main">
                      <span className="bindings-kind-badge">{c.kind}</span>
                      <span className="bindings-row-name">{c.name}</span>
                      <span className="bindings-row-meta">
                        {c.dialect_driver} · {c.username}@{c.host}
                        {c.port != null ? `:${c.port}` : ""}/{c.database}
                      </span>
                    </div>
                    <button
                      type="button"
                      className="bindings-del"
                      title="Delete binding"
                      onClick={() => void remove(c.id)}
                    >
                      Delete
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <button
              type="button"
              className="bindings-new"
              onClick={() => setStep({ view: "pick-kind" })}
            >
              + New binding
            </button>
          </div>
        )}

        {step.view === "pick-kind" && (
          <div className="bindings-body">
            <p className="bindings-hint">Choose a binding kind:</p>
            <div className="bindings-kind-grid">
              {KINDS.map((k) => (
                <button key={k} type="button" className="bindings-kind-card" onClick={() => startForm(k)}>
                  <span className="bindings-kind-badge">{k}</span>
                  <span>{KIND_FORMS[k].label}</span>
                </button>
              ))}
            </div>
            <button type="button" className="bindings-back" onClick={() => setStep({ view: "list" })}>
              ← Back
            </button>
          </div>
        )}

        {step.view === "form" && (
          <div className="bindings-body">
            <p className="bindings-hint">
              New <strong>{step.kind}</strong> binding
            </p>
            {formError && <div className="bindings-error">{formError}</div>}
            <form
              className="bindings-form"
              onSubmit={(e) => {
                e.preventDefault();
                void submit(step.kind);
              }}
            >
              {KIND_FORMS[step.kind].fields.map((f) => (
                <label key={f.name} className="bindings-field">
                  <span>
                    {f.label}
                    {f.required && <em className="bindings-req"> *</em>}
                  </span>
                  {f.type === "select" ? (
                    <select
                      value={form[f.name] ?? ""}
                      onChange={(e) => setForm((s) => ({ ...s, [f.name]: e.target.value }))}
                    >
                      {f.options!.map((o) => (
                        <option key={o} value={o}>{o}</option>
                      ))}
                    </select>
                  ) : (
                    <input
                      type={f.type}
                      value={form[f.name] ?? ""}
                      placeholder={f.placeholder}
                      onChange={(e) => setForm((s) => ({ ...s, [f.name]: e.target.value }))}
                    />
                  )}
                </label>
              ))}
              <div className="bindings-form-actions">
                <button type="button" className="bindings-back" onClick={() => setStep({ view: "pick-kind" })}>
                  ← Back
                </button>
                <button type="submit" className="bindings-save" disabled={saving}>
                  {saving ? "Saving…" : "Save binding"}
                </button>
              </div>
            </form>
          </div>
        )}
      </div>
    </div>
  );
}
