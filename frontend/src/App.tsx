import { ReactFlowProvider } from "@xyflow/react";
import Canvas from "./components/Canvas";
import InputModal from "./components/InputModal";
import Palette from "./components/Palette";
import RightPanel from "./components/RightPanel";
import BindingsMenu from "./components/BindingsMenu";
import { useBindingsStore } from "./store/useBindingsStore";

export default function App() {
  const openBindings = useBindingsStore((s) => s.openMenu);
  return (
    <ReactFlowProvider>
      <div className="app-shell">
        <header className="app-header">
          <h1>AI Pipeline — Graph Builder</h1>
          <button type="button" className="header-bindings-btn" onClick={openBindings}>
            Bindings
          </button>
        </header>
        <div className="app-body">
          <Palette />
          <Canvas />
          <RightPanel />
        </div>
      </div>
      <InputModal />
      <BindingsMenu />
    </ReactFlowProvider>
  );
}
