import { useState } from "react";
import { ReactFlowProvider } from "@xyflow/react";
import Canvas from "./components/Canvas";
import InputModal from "./components/InputModal";
import NodePicker from "./components/NodePicker";
import RightPanel from "./components/RightPanel";
import BindingsMenu from "./components/BindingsMenu";
import SchemaStudio from "./components/SchemaStudio";
import { useBindingsStore } from "./store/useBindingsStore";

type View = "builder" | "schemas";

export default function App() {
  const openBindings = useBindingsStore((s) => s.openMenu);
  const [view, setView] = useState<View>("builder");
  const [pickerOpen, setPickerOpen] = useState(false);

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
            <Canvas onAddNode={() => setPickerOpen(true)} />
            <RightPanel />
          </div>
          {pickerOpen && <NodePicker onClose={() => setPickerOpen(false)} />}
          <InputModal />
          <BindingsMenu />
        </ReactFlowProvider>
      ) : (
        <SchemaStudio />
      )}
    </div>
  );
}
