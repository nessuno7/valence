import { useCallback, useRef, useState } from "react";
import Editor from "@monaco-editor/react";
import "../lib/monaco"; // configures the loader (self-hosted monaco) before Editor mounts
import { useNodeStore, codeInstructions } from "../store/useNodeStore";
import ContractPreviewGraph from "./ContractPreviewGraph";
import { baseType, schemaFields } from "../lib/schemaTypes";
import type { SchemaCatalog } from "../api/types";

// Recursive field tree: any field whose type is itself a catalog schema expands
// inline, so nested models are shown to their leaves. `path` guards schema cycles.
function SchemaTree({
  schema,
  catalog,
  path,
}: {
  schema: string;
  catalog: SchemaCatalog | null;
  path: string[];
}) {
  const fields = schemaFields(schema, catalog);
  if (!fields || fields.length === 0) return null;
  const here = baseType(schema);
  return (
    <ul className="nce-tree">
      {fields.map((f) => {
        const child = baseType(f.type);
        const expand = !!schemaFields(f.type, catalog) && !path.includes(child);
        return (
          <li key={f.name} className="nce-tree-row">
            <span className="nce-field-name">{f.name}</span>
            <span className="nce-field-type">
              : <code>{f.type}</code>
            </span>
            {expand && <SchemaTree schema={f.type} catalog={catalog} path={[...path, here]} />}
          </li>
        );
      })}
    </ul>
  );
}

const MIN_EDITOR_H = 120;

// Right-hand pane for code-driven user nodes. Top: the run() signature + the return
// shape as a nested field tree, above the contract's dependency graph. A draggable
// handle splits that from the Monaco editor below (drag up to grow the editor).
export default function NodeCodeEditor() {
  const contract = useNodeStore((s) => s.draft.contract);
  const structure = useNodeStore((s) => s.contractStructure);
  const catalog = useNodeStore((s) => s.schemaCatalog);
  const code = useNodeStore((s) => s.draft.code);
  const setField = useNodeStore((s) => s.setField);
  const type = useNodeStore((s) => s.draft.type);
  const baseTypes = useNodeStore((s) => s.baseTypes);
  const instructions = codeInstructions(baseTypes, type);

  const [editorH, setEditorH] = useState(300);
  // Help panel is a plain toggle — only the Help button changes it, so typing or
  // clicking anywhere in the editor never dismisses it (stays open while coding).
  const [helpOpen, setHelpOpen] = useState(false);
  // Separate toggle for the run() contract rules, pinned top-right of the params
  // section (same plain-toggle behaviour as the editor's Help).
  const [rulesOpen, setRulesOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  // Drag the handle to resize: dragging UP grows the editor. Clamp so both the
  // top region (min 80px) and the editor (MIN_EDITOR_H) keep a usable height.
  const onHandleDown = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      const startY = e.clientY;
      const startH = editorH;
      const wrapH = wrapRef.current?.clientHeight ?? Infinity;
      const onMove = (ev: MouseEvent) => {
        const next = startH + (startY - ev.clientY);
        setEditorH(Math.max(MIN_EDITOR_H, Math.min(next, wrapH - 80)));
      };
      const onUp = () => {
        window.removeEventListener("mousemove", onMove);
        window.removeEventListener("mouseup", onUp);
      };
      window.addEventListener("mousemove", onMove);
      window.addEventListener("mouseup", onUp);
    },
    [editorH],
  );

  if (!contract) {
    return <div className="muted small schema-graph-empty">Select a contract to author the node's code.</div>;
  }
  const ready = structure && structure.name === contract;

  return (
    <div className="nce-pane" ref={wrapRef}>
      <div className="nce-top">
        <button
          type="button"
          className="nce-help-btn nce-rules-btn"
          onClick={() => setRulesOpen((v) => !v)}
          title="How to write this node's run() function"
        >
          {rulesOpen ? "✕ Help" : "? Help"}
        </button>
        {rulesOpen && (
          <aside className="nce-rules-panel">
            <div className="nce-rules-title">
              Writing <code>run()</code>
            </div>
            <ul className="nce-rules-list">
              <li>
                Define one top-level function named exactly <code>run</code>.
              </li>
              <li>
                Signature is always <code>def run(configs=None, **ports): ...</code> — your input ports arrive
                as keyword args by port name, in <code>ports</code>.
              </li>
              <li>
                Read inputs through those keyword args following the input schema, e.g.{" "}
                <code>ports["default"]["money"]["cents"]</code>; list/collection fields live under{" "}
                <code>["items"]</code>.
              </li>
              <li>File inputs arrive already loaded as pandas DataFrames at their field position.</li>
              <li>
                Return a dict matching the output schema. For a file output, just return a DataFrame — it's
                saved and turned into a file automatically.
              </li>
              <li>You may define any classes, helpers, constants, imports at top level.</li>
              <li>
                No extra imports beyond the sandbox image (pandas, pyarrow, stdlib). No network / no pip at run
                time.
              </li>
              <li>Errors are reported back structurally — nothing passes silently.</li>
            </ul>
          </aside>
        )}
        <div className="nce-mapping-scroll">
          {ready ? (
            <>
              <section className="nce-section">
                <div className="nce-section-title">
                  <div className="nce-lc nce-code">
                    <span className="tok-kw">def</span> <span className="tok-fn">run</span>
                    <span className="tok-paren">()</span>
                  </div>
                  <div>params → input ports + configs</div>
                </div>
                {structure.inputs.length === 0 ? (
                  <div className="muted small">No input ports.</div>
                ) : (
                  structure.inputs.map((p) => (
                    <div key={p.name} className="nce-block">
                      <span className="nce-field-name">{p.name}</span>
                      <span className="nce-field-type">
                        : <code>{p.schema}</code>
                      </span>
                      <SchemaTree schema={p.schema} catalog={catalog} path={[]} />
                    </div>
                  ))
                )}
                {structure.config && (
                  <div className="nce-block">
                    <span className="nce-field-name">configs</span>
                    <span className="nce-field-type">
                      : <code>{structure.config}</code>
                    </span>
                    <SchemaTree schema={structure.config} catalog={catalog} path={[]} />
                  </div>
                )}
              </section>
              <section className="nce-section">
                <div className="nce-section-title">return dict → output slots</div>
                {structure.outputs.length === 0 ? (
                  <div className="muted small">No output slots.</div>
                ) : (
                  structure.outputs.map((p) => (
                    <div key={p.name} className="nce-block">
                      <span className="nce-field-name">{p.name}</span>
                      <span className="nce-field-type">
                        : <code>{p.schema}</code>
                      </span>
                      <SchemaTree schema={p.schema} catalog={catalog} path={[]} />
                    </div>
                  ))
                )}
              </section>
            </>
          ) : (
            <div className="muted small">Loading contract…</div>
          )}
        </div>
        <div className="nce-graph">
          <ContractPreviewGraph />
        </div>
      </div>

      <div className="nce-handle" onMouseDown={onHandleDown} title="Drag to resize the editor" />

      <div className="nce-editor-row" style={{ height: editorH }}>
        <div className="nce-editor">
          <Editor
            language="python"
            theme="vs-dark"
            value={code}
            onChange={(v) => setField({ code: v ?? "" })}
            options={{
              minimap: { enabled: false },
              fontSize: 13,
              tabSize: 4,
              scrollBeyondLastLine: false,
              automaticLayout: true,
              padding: { top: 36 }, // ~2 lines of breathing room below the resize handle
            }}
          />
          <button
            type="button"
            className="nce-help-btn"
            onClick={() => setHelpOpen((v) => !v)}
            title="Show how to write this node's code"
          >
            {helpOpen ? "✕ Help" : "? Help"}
          </button>
        </div>
        {helpOpen && (
          <aside className="nce-help-panel">
            <div className="nce-help-title">How to write this node's code</div>
            <pre className="nce-help-body">{instructions || "No instructions for this node type."}</pre>
          </aside>
        )}
      </div>
    </div>
  );
}
