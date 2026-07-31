import { useEffect, useState } from "react";
import { useBindingsStore } from "../store/useBindingsStore";
import { BINDING_KINDS, KINDS, kindDef, type BindingKind } from "../bindings/kinds";

type Step = { view: "list" } | { view: "pick-kind" } | { view: "form"; kind: BindingKind };

export default function BindingsMenu() {
  const menuOpen = useBindingsStore((s) => s.menuOpen);
  const closeMenu = useBindingsStore((s) => s.closeMenu);
  const connections = useBindingsStore((s) => s.connections);
  const loaded = useBindingsStore((s) => s.loaded);
  const error = useBindingsStore((s) => s.error);
  const load = useBindingsStore((s) => s.load);
  const create = useBindingsStore((s) => s.create);
  const remove = useBindingsStore((s) => s.remove);

  const openMenu = useBindingsStore((s) => s.openMenu);

  const [step, setStep] = useState<Step>({ view: "list" });
  const [form, setForm] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Load the connection list the first time the menu opens.
  useEffect(() => {
    if (menuOpen && !loaded) void load();
  }, [menuOpen, loaded, load]);

  // The oauth2_authcode callback bounces the browser back here with a result flag.
  // Surface it, refresh the list (tokens/status changed), and drop the query params.
  useEffect(() => {
    const p = new URLSearchParams(window.location.search);
    if (!p.has("binding_connected") && !p.has("binding_error")) return;
    setNotice(p.has("binding_error") ? `Login failed: ${p.get("binding_error")}` : "Binding connected.");
    window.history.replaceState({}, "", window.location.pathname);
    void load();
    openMenu();
  }, [load, openMenu]);

  // Reset to the list view each time the menu is (re)opened.
  useEffect(() => {
    if (menuOpen) {
      setStep({ view: "list" });
      setForm({});
      setFormError(null);
    }
  }, [menuOpen]);

  if (!menuOpen) return null;

  const startForm = (kind: BindingKind) => {
    // Seed selects with their first option so the control isn't blank.
    const seed: Record<string, string> = {};
    for (const f of BINDING_KINDS[kind].fields) {
      if (f.type === "select" && f.options?.length) seed[f.name] = f.options[0];
    }
    setForm(seed);
    setFormError(null);
    setStep({ view: "form", kind });
  };

  // A conditional field is only active when its `showIf` value matches the form.
  const isVisible = (f: { showIf?: { field: string; in: string[] } }) =>
    !f.showIf || f.showIf.in.includes(form[f.showIf.field] ?? "");

  const submit = async (kind: BindingKind) => {
    const def = BINDING_KINDS[kind];
    for (const f of def.fields) {
      if (!isVisible(f)) continue;      // skip hidden fields (e.g. non-selected auth type)
      if (f.required && !form[f.name]?.trim()) {
        setFormError(`${f.label} is required`);
        return;
      }
    }
    setSaving(true);
    setFormError(null);
    // The kind's registry entry builds the typed payload from the form strings.
    const saved = await create(kind, form);
    setSaving(false);
    if (saved) {
      // A kind may hook create (e.g. oauth2_authcode redirects the browser to log in).
      await BINDING_KINDS[kind].onCreated?.(saved as never);
      setStep({ view: "list" });
    } else {
      setFormError(useBindingsStore.getState().error ?? "Failed to save");
    }
  };

  return (
    <div className="bindings-overlay" onClick={closeMenu}>
      <div className="bindings-modal" onClick={(e) => e.stopPropagation()}>
        <header className="bindings-head">
          <h2>Bindings</h2>
          <button type="button" className="bindings-close" onClick={closeMenu}>×</button>
        </header>

        {error && step.view === "list" && <div className="bindings-error">{error}</div>}
        {notice && step.view === "list" && <div className="bindings-notice">{notice}</div>}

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
                      <span
                        className="bindings-kind-badge"
                        style={{ background: BINDING_KINDS[c.kind].colour, color: BINDING_KINDS[c.kind].fg }}
                      >
                        {c.kind}
                      </span>
                      <span className="bindings-row-name">{c.name}</span>
                      <span className="bindings-row-meta">
                        {kindDef(c.kind)?.meta(c as never)}
                      </span>
                    </div>
                    {(() => {
                      const action = kindDef(c.kind)?.rowAction?.(c as never);
                      return action ? (
                        <button type="button" className="bindings-action" onClick={action.run}>
                          {action.label}
                        </button>
                      ) : null;
                    })()}
                    <button
                      type="button"
                      className="bindings-del"
                      title="Delete binding"
                      onClick={() => void remove(c.id, c.kind)}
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
                  <span
                    className="bindings-kind-badge"
                    style={{ background: BINDING_KINDS[k].colour, color: BINDING_KINDS[k].fg }}
                  >
                    {k}
                  </span>
                  <span>{BINDING_KINDS[k].label}</span>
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
              {BINDING_KINDS[step.kind].fields.filter(isVisible).map((f) => (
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
