import { useEffect, useState } from "react";
import SchemaWorkspace from "./SchemaWorkspace";
import ContractWorkspace from "./ContractWorkspace";
import { useSchemaStore } from "../store/useSchemaStore";
import { useContractStore } from "../store/useContractStore";

// The authoring "studio": a side rail to pick what you're creating, and the
// matching workspace. Schemas and Contracts are wired to a backend; Full Nodes
// has no API yet, so it renders as a disabled placeholder.
type Section = "schemas" | "contracts" | "nodes";
const SECTIONS: { key: Section; label: string; enabled: boolean }[] = [
  { key: "schemas", label: "Schemas", enabled: true },
  { key: "contracts", label: "Contracts", enabled: true },
  { key: "nodes", label: "Full Nodes", enabled: false },
];

export default function SchemaStudio() {
  const [section, setSection] = useState<Section>("schemas");
  const refresh = useSchemaStore((s) => s.refresh);
  const refreshContracts = useContractStore((s) => s.refresh);

  useEffect(() => {
    refresh();
    refreshContracts();
  }, [refresh, refreshContracts]);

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
        {section === "contracts" && <ContractWorkspace />}
      </div>
    </div>
  );
}
