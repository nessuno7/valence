import { Background, Controls, MiniMap, Panel, ReactFlow } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { nodeTypes } from "../nodes";
import { useGraphStore, type PipelineRFEdge, type PipelineRFNode } from "../store/useGraphStore";

export default function Canvas({ onAddNode }: { onAddNode: () => void }) {
  const nodes = useGraphStore((s) => s.nodes);
  const edges = useGraphStore((s) => s.edges);
  const onNodesChange = useGraphStore((s) => s.onNodesChange);
  const onEdgesChange = useGraphStore((s) => s.onEdgesChange);
  const onConnect = useGraphStore((s) => s.onConnect);
  const setSelectedNode = useGraphStore((s) => s.setSelectedNode);
  const awaitingInput = useGraphStore((s) => s.run.awaitingInput);
  const openInputModal = useGraphStore((s) => s.openInputModal);

  return (
    <div className="canvas">
      <ReactFlow<PipelineRFNode, PipelineRFEdge>
        nodes={nodes}
        edges={edges}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        nodeTypes={nodeTypes}
        onNodeClick={(_e, n) => {
          setSelectedNode(n.id);
          // Clicking a node that's blocking on input opens its form modal.
          if (n.id in awaitingInput) openInputModal(n.id);
        }}
        onPaneClick={() => setSelectedNode(null)}
        fitView
      >
        <Background />
        <MiniMap pannable zoomable />
        {/* Big + sits at bottom-left, above the zoom/lock controls. */}
        <Panel position="bottom-left" className="canvas-add-panel">
          <button
            type="button"
            className="canvas-add-btn"
            onClick={onAddNode}
            title="Add node"
            aria-label="Add node"
          >
            ＋
          </button>
        </Panel>
        <Controls />
      </ReactFlow>
    </div>
  );
}
