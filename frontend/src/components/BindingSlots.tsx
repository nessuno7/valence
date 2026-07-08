import { useState } from "react";
import { useGraphStore } from "../store/useGraphStore";
import { useBindingsStore } from "../store/useBindingsStore";
import { kindDef } from "../bindings/kinds";
import type { ResourceRef } from "../api/types";

// The row of binding slots along a node's top edge. One chip per declared slot
// (alias -> kind from the node spec):
//   • empty slot  → "+ alias" chip; click opens a picker of saved connections of
//                   that kind; choosing one attaches it.
//   • filled slot → a tag showing the kind; click shows the connection's details
//                   (everything except secrets, which the API never returns) plus
//                   a detach (×).
// All interactive bits carry `nodrag` so clicks don't drag the node on the canvas.
export default function BindingSlots({
  nodeId,
  slots,
  attached,
}: {
  nodeId: string;
  slots: Record<string, string>;              // alias -> kind
  attached: Record<string, ResourceRef>;      // alias -> ResourceRef
}) {
  const setNodeBinding = useGraphStore((s) => s.setNodeBinding);
  const byKind = useBindingsStore((s) => s.byKind);
  const byId = useBindingsStore((s) => s.byId);
  // Also subscribe to the connection list so a new binding created in the menu
  // shows up in the picker without a manual refresh.
  useBindingsStore((s) => s.connections);

  // Which slot's popover/picker is open (alias), or null.
  const [open, setOpen] = useState<string | null>(null);

  const aliases = Object.keys(slots);
  if (aliases.length === 0) return null;

  return (
    <div className="pn-slots nodrag">
      {aliases.map((alias) => {
        const kind = slots[alias];
        const ref = attached[alias];
        const conn = ref ? byId(ref.id) : undefined;
        const isOpen = open === alias;

        return (
          <div key={alias} className="pn-slot">
            {ref ? (
              <button
                type="button"
                className="pn-slot-tag nodrag"
                title={`${alias}: ${conn ? conn.name : "unknown connection"}`}
                onClick={(e) => {
                  e.stopPropagation();
                  setOpen(isOpen ? null : alias);
                }}
              >
                <span
                  className="pn-slot-kind"
                  style={{ background: kindDef(ref.kind)?.colour, color: kindDef(ref.kind)?.fg }}
                >
                  {ref.kind}
                </span>
                <span className="pn-slot-alias">{alias}</span>
              </button>
            ) : (
              <button
                type="button"
                className="pn-slot-empty nodrag"
                title={`Attach a ${kind} binding to slot '${alias}'`}
                onClick={(e) => {
                  e.stopPropagation();
                  setOpen(isOpen ? null : alias);
                }}
              >
                + {alias}
                <span className="pn-slot-kind-hint">{kind}</span>
              </button>
            )}

            {isOpen && ref && (
              <div className="pn-slot-pop nodrag" onClick={(e) => e.stopPropagation()}>
                <div className="pn-slot-pop-head">
                  <strong>{alias}</strong>
                  <button
                    type="button"
                    className="pn-slot-detach nodrag"
                    title="Detach binding"
                    onClick={() => {
                      setNodeBinding(nodeId, alias, null);
                      setOpen(null);
                    }}
                  >
                    detach ×
                  </button>
                </div>
                {conn ? (
                  <dl className="pn-slot-details">
                    <div><dt>name</dt><dd>{conn.name}</dd></div>
                    {kindDef(conn.kind)?.details(conn as never).map(([k, v]) => (
                      <div key={k}><dt>{k}</dt><dd>{v}</dd></div>
                    ))}
                  </dl>
                ) : (
                  <div className="pn-slot-missing">
                    Connection not found (deleted?). Detach and re-attach.
                  </div>
                )}
              </div>
            )}

            {isOpen && !ref && (
              <div className="pn-slot-pop nodrag" onClick={(e) => e.stopPropagation()}>
                <div className="pn-slot-pop-head">
                  <strong>attach {kind}</strong>
                </div>
                {byKind(kind).length === 0 ? (
                  <div className="pn-slot-missing">
                    No {kind} bindings yet — create one in the Bindings menu.
                  </div>
                ) : (
                  <ul className="pn-slot-picklist">
                    {byKind(kind).map((c) => (
                      <li key={c.id}>
                        <button
                          type="button"
                          className="pn-slot-pick nodrag"
                          onClick={() => {
                            setNodeBinding(nodeId, alias, { kind, alias, id: c.id });
                            setOpen(null);
                          }}
                        >
                          {c.name} <span className="pn-slot-pick-meta">{kindDef(c.kind)?.meta(c as never)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
