import { useEffect, useState } from "react";
import SchemaWorkspace from "./SchemaWorkspace";
import { useSchemaStore } from "../store/useSchemaStore";

// The authoring "studio": a side rail to pick what you're creating, and the
// matching workspace. Only Schemas is wired to a backend today — Contracts and
// Full Nodes have no API yet, so they render as disabled placeholders.
type Section = "schemas" | "contracts" | "nodes";
const SECTIONS: { key: Section; label: string; enabled: boolean }[] = [
  { key: "schemas", label: "Schemas", enabled: true },
  { key: "contracts", label: "Contracts", enabled: false },
  { key: "nodes", label: "Full Nodes", enabled: false },
];

export default function SchemaStudio() {
  const [section, setSection] = useState<Section>("schemas");
  const refresh = useSchemaStore((s) => s.refresh);

  useEffect(() => {
    refresh();
  }, [refresh]);

  return (
    <div className="studio">
      <nav className="studio-rail">
        <div className="studio-rail-title">Create</div>
        {SECTIONS.map((s) => (
          <button
            key={s.key}
            className={`studio-rail-btn${section === s.key ? " active" : ""}`}
            disabled={!s.enabled}
            title={s.enabled ? undefined : "Coming soon — no backend yet"}
            onClick={() => s.enabled && setSection(s.key)}
          >
            <span>{s.label}</span>
            {!s.enabled && <span className="studio-soon">soon</span>}
          </button>
        ))}
      </nav>
      <div className="studio-main">
        {section === "schemas" && <SchemaWorkspace />}
      </div>
    </div>
  );
}
