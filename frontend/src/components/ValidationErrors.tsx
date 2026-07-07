import { useGraphStore } from "../store/useGraphStore";

// Backend errors look like: "Node 'g1' (v1_gate): config invalid — [...]"
// or "Edge ... references unknown node 'foo'". Pull the first quoted token
// out so we can highlight the offending node on the canvas.
export function parseInvalidNodeIds(errors: string[]): Set<string> {
  const ids = new Set<string>();
  for (const err of errors) {
    const m = err.match(/'([^']+)'/);
    if (m) ids.add(m[1]);
  }
  return ids;
}

export default function ValidationErrors({
  apiError,
  validationErrors,
  warnings = [],
}: {
  apiError: string | null;
  validationErrors: string[];
  warnings?: string[];
}) {
  const setSelectedNode = useGraphStore((s) => s.setSelectedNode);
  const nodeIds = useGraphStore((s) => new Set(s.nodes.map((n) => n.id)));

  if (!apiError && validationErrors.length === 0 && warnings.length === 0) return null;

  const handleClickError = (err: string) => {
    const m = err.match(/'([^']+)'/);
    if (m && nodeIds.has(m[1])) setSelectedNode(m[1]);
  };

  return (
    <div className="errors">
      {apiError && <div className="error-banner">{apiError}</div>}
      {validationErrors.length > 0 && (
        <>
          {/* ── invalid-graph summary banner ─────────────────────── */}
          <div className="invalid-banner">
            Graph has {validationErrors.length}{" "}
            {validationErrors.length === 1 ? "validation issue" : "validation issues"}
          </div>
          {/* ── end summary banner ──────────────────────────────── */}
          <div className="error-title">Validation errors</div>
          <ul className="error-list">
            {validationErrors.map((e, i) => {
              const m = e.match(/'([^']+)'/);
              const clickable = m && nodeIds.has(m[1]);
              return (
                <li
                  key={i}
                  className={clickable ? "error-row clickable" : "error-row"}
                  onClick={clickable ? () => handleClickError(e) : undefined}
                  title={clickable ? `Select node ${m![1]}` : undefined}
                >
                  {e}
                </li>
              );
            })}
          </ul>
        </>
      )}
      {/* ── warnings: non-blocking advisories (graph is still valid) ── */}
      {warnings.length > 0 && (
        <>
          <div className="warning-title">
            {warnings.length} {warnings.length === 1 ? "warning" : "warnings"}
          </div>
          <ul className="error-list">
            {warnings.map((w, i) => {
              const m = w.match(/'([^']+)'/);
              const clickable = m && nodeIds.has(m[1]);
              return (
                <li
                  key={i}
                  className={clickable ? "warning-row clickable" : "warning-row"}
                  onClick={clickable ? () => handleClickError(w) : undefined}
                  title={clickable ? `Select node ${m![1]}` : undefined}
                >
                  ⚠ {w}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}
