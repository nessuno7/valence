import { ReactFlowProvider } from "@xyflow/react";
import Canvas from "./components/Canvas";
import InputModal from "./components/InputModal";
import Palette from "./components/Palette";
import RightPanel from "./components/RightPanel";

export default function App() {
  return (
    <ReactFlowProvider>
      <div className="app-shell">
        <header className="app-header">
          <h1>AI Pipeline — Graph Builder</h1>
        </header>
        <div className="app-body">
          <Palette />
          <Canvas />
          <RightPanel />
        </div>
      </div>
      <InputModal />
    </ReactFlowProvider>
  );
}
