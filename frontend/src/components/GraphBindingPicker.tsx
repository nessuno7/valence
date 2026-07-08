import { useState } from "react";
import { useGraphStore } from "../store/useGraphStore";
import { useBindingsStore } from "../store/useBindingsStore";
import { kindDef } from "../bindings/kinds";

// A graph-level binding picker for one platform default (alias + kind fetched from
// the backend's /resources/graph-defaults). Renders the same chip + popover as a
// node binding slot: the platform default first, then the user's saved bindings of
// this kind. Fully generic — colour, label and per-row meta come from the kind
// registry (bindings/kinds), so a new default kind needs zero changes here.
export default function GraphBindingPicker({ alias, kind }: { alias: string; kind: string }) {
  const graphResources = useGraphStore((s) => s.graphResources);
  const setGraphBinding = useGraphStore((s) => s.setGraphBinding);
  const connections = useBindingsStore((s) => s.connections);
  const [open, setOpen] = useState(false);

  const def = kindDef(kind);
  const label = def?.label ?? kind;
  const options = connections.filter((c) => c.kind === kind);
  const currentId = graphResources[alias]?.id;
  const selected = currentId ? options.find((b) => b.id === currentId) : undefined;

  return (
    <div className="field">
      <span>{label} (whole graph)</span>
      <div className="pn-slot" style={{ alignSelf: "flex-start" }}>
        <button
          type="button"
          className="pn-slot-tag"
          title={`Choose the ${label} binding for the whole graph`}
          onClick={() => setOpen((o) => !o)}
        >
          <span className="pn-slot-kind" style={{ background: def?.colour, color: def?.fg }}>
            {kind}
          </span>
          <span className="pn-slot-alias">
            {selected ? selected.name : "Default (platform)"}
          </span>
        </button>
        {open && (
          <div className="pn-slot-pop" onClick={(e) => e.stopPropagation()}>
            <div className="pn-slot-pop-head">
              <strong>{alias}</strong>
            </div>
            <ul className="pn-slot-picklist">
              <li>
                <button
                  type="button"
                  className="pn-slot-pick"
                  onClick={() => {
                    setGraphBinding(alias, kind, null);
                    setOpen(false);
                  }}
                >
                  Default (platform)
                  {!selected && <span className="pn-slot-pick-meta"> · current</span>}
                </button>
              </li>
              {options.map((b) => (
                <li key={b.id}>
                  <button
                    type="button"
                    className="pn-slot-pick"
                    onClick={() => {
                      setGraphBinding(alias, kind, b.id);
                      setOpen(false);
                    }}
                  >
                    {b.name}{" "}
                    <span className="pn-slot-pick-meta">
                      {def?.meta(b as never) ?? ""}
                      {selected?.id === b.id ? " · current" : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </div>
  );
}
