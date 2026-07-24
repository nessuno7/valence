import { useState } from "react";
import { useGraphStore } from "../store/useGraphStore";
import { useBindingsStore } from "../store/useBindingsStore";
import { kindDef, KINDS, type BindingKind } from "../bindings/kinds";
import type { ResourceRef } from "../api/types";

// The row of binding slots along a node's top edge. One chip per declared slot
// (alias -> kind from the node spec):
//   • empty slot  → "+ alias" chip; click opens a picker of saved connections of
//                   that kind; choosing one attaches it.
//   • filled slot → a tag showing the kind; click shows the connection's details
//                   (everything except secrets, which the API never returns) plus
//                   a detach (×).
// Undeclared bindings (an alias the node's spec doesn't list) are legal on the
// backend — validate_node_bindings only checks declared slots and never rejects
// extras — so any node can also carry ad-hoc bindings. Those render as filled
// chips too, and a trailing bare "+" adds one of any kind under a free alias
// (as long as the alias isn't already taken on this node).
// All interactive bits carry `nodrag` so clicks don't drag the node on the canvas.
export default function BindingSlots({
  nodeId,
  slots,
  attached,
}: {
  nodeId: string;
  slots: Record<string, string>;              // alias -> kind (declared)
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
  // The ad-hoc "add any binding" flow, or null when closed.
  const [adding, setAdding] = useState<{ alias: string; kind: BindingKind | null } | null>(null);

  // Declared slots first (in spec order), then any attached alias the spec
  // doesn't declare (ad-hoc bindings added via the bare "+").
  const declared = Object.keys(slots);
  const extra = Object.keys(attached).filter((a) => !(a in slots));
  const aliases = [...declared, ...extra];

  // Aliases already in use on this node — an ad-hoc binding must not reuse one.
  const taken = new Set([...declared, ...Object.keys(attached)]);

  return (
    <div className="pn-slots nodrag">
      {aliases.map((alias) => {
        const ref = attached[alias];
        // Declared slots know their kind from the spec; ad-hoc ones carry it on
        // the ref itself.
        const kind = slots[alias] ?? ref?.kind ?? "";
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

      {/* Ad-hoc "add any binding" — a bare "+" that lets you attach a binding of
          any kind under a free alias not already used on this node. */}
      <div className="pn-slot">
        <button
          type="button"
          className="pn-slot-empty pn-slot-add nodrag"
          title="Attach a binding of any kind under a new alias"
          onClick={(e) => {
            e.stopPropagation();
            setOpen(null);
            setAdding(adding ? null : { alias: "", kind: null });
          }}
        >
          +
        </button>

        {adding && (() => {
          const aliasTrim = adding.alias.trim();
          const aliasTaken = aliasTrim.length > 0 && taken.has(aliasTrim);
          const aliasOk = aliasTrim.length > 0 && !aliasTaken;
          return (
            <div className="pn-slot-pop nodrag" onClick={(e) => e.stopPropagation()}>
              <div className="pn-slot-pop-head">
                <strong>attach binding</strong>
              </div>
              <input
                type="text"
                className="pn-slot-add-alias nodrag"
                placeholder="alias"
                value={adding.alias}
                autoFocus
                onChange={(e) => setAdding((a) => (a ? { ...a, alias: e.target.value } : a))}
              />
              {aliasTaken && (
                <div className="pn-slot-missing">Alias “{aliasTrim}” is already used here.</div>
              )}
              <div className="pn-slot-add-kinds">
                {KINDS.map((k) => (
                  <button
                    key={k}
                    type="button"
                    className="pn-slot-kind pn-slot-add-kind nodrag"
                    disabled={!aliasOk}
                    aria-pressed={adding.kind === k}
                    style={{
                      background: kindDef(k)?.colour,
                      color: kindDef(k)?.fg,
                      opacity: adding.kind && adding.kind !== k ? 0.4 : 1,
                    }}
                    onClick={() => setAdding((a) => (a ? { ...a, kind: k } : a))}
                  >
                    {k}
                  </button>
                ))}
              </div>
              {aliasOk && adding.kind && (
                byKind(adding.kind).length === 0 ? (
                  <div className="pn-slot-missing">
                    No {adding.kind} bindings yet — create one in the Bindings menu.
                  </div>
                ) : (
                  <ul className="pn-slot-picklist">
                    {byKind(adding.kind).map((c) => (
                      <li key={c.id}>
                        <button
                          type="button"
                          className="pn-slot-pick nodrag"
                          onClick={() => {
                            setNodeBinding(nodeId, aliasTrim, { kind: adding.kind!, alias: aliasTrim, id: c.id });
                            setAdding(null);
                          }}
                        >
                          {c.name} <span className="pn-slot-pick-meta">{kindDef(c.kind)?.meta(c as never)}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )
              )}
            </div>
          );
        })()}
      </div>
    </div>
  );
}
