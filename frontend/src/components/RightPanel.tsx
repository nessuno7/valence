import { useGraphStore } from "../store/useGraphStore";
import GraphActions from "./GraphActions";
import NodeConfigForm from "./NodeConfigForm";
import RunControls from "./RunControls";
import ValidationErrors from "./ValidationErrors";

export default function RightPanel() {
  const selectedNodeId = useGraphStore((s) => s.selectedNodeId);
  const validationErrors = useGraphStore((s) => s.validationErrors);
  const apiError = useGraphStore((s) => s.apiError);

  const hasErrors = apiError !== null || validationErrors.length > 0;

  return (
    <aside className="right-panel">
      {/* ── validation banner pinned to top so it's never missed ── */}
      {hasErrors && (
        <>
          <ValidationErrors apiError={apiError} validationErrors={validationErrors} />
          <hr />
        </>
      )}
      {/* ── end pinned banner ──────────────────────────────────── */}
      {selectedNodeId ? (
        <NodeConfigForm nodeId={selectedNodeId} />
      ) : (
        <>
          <GraphActions />
          <hr />
          <RunControls />
        </>
      )}
    </aside>
  );
}
