import PipelineNode from "./PipelineNode";

export const nodeTypes = {
  pipeline: PipelineNode,
} as const;

export { PipelineNode };
export type { PipelineNodeData } from "./PipelineNode";
