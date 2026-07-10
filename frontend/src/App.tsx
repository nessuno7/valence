import { useState } from "react";
import { ReactFlowProvider } from "@xyflow/react";
import Canvas from "./components/Canvas";
import InputModal from "./components/InputModal";
import Palette from "./components/Palette";
import RightPanel from "./components/RightPanel";
import BindingsMenu from "./components/BindingsMenu";
import SchemaStudio from "./components/SchemaStudio";
import { useBindingsStore } from "./store/useBindingsStore";

type View = "builder" | "schemas";

export default function App() {
  const openBindings = useBindingsStore((s) => s.openMenu);
  const [view, setView] = useState<View>("builder");

  return (
    <div className="app-shell">
      <header className="app-header">
        <h1>AI Pipeline — Graph Builder</h1>
        <div className="header-nav">
          <button
            className={`header-tab${view === "builder" ? " active" : ""}`}
            onClick={() => setView("builder")}
          >
            Graph
          </button>
          <button
            className={`header-tab${view === "schemas" ? " active" : ""}`}
            onClick={() => setView("schemas")}
          >
            Schemas
          </button>
          {view === "builder" && (
            <button type="button" className="header-bindings-btn" onClick={openBindings}>
              Bindings
            </button>
          )}
        </div>
      </header>

      {view === "builder" ? (
        <ReactFlowProvider>
          <div className="app-body">
            <Palette />
            <Canvas />
            <RightPanel />
          </div>
          <InputModal />
          <BindingsMenu />
        </ReactFlowProvider>
      ) : (
        <SchemaStudio />
      )}
    </div>
  );
}
