// Mirrors app/workflow_engine/core/{node,edge,graph}.py and the /graphs, /runs router shapes.

export type NodeDef = {
  id: string;
  type: string;
  config: Record<string, unknown>;
};

export type EdgeDef = {
  from_node_id: string;
  from_slot: string;
  to_node_id: string;
  to_port: string;
};

export type GraphDef = {
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
};

export type GraphPayload = {
  name: string;
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
};

export type GraphSaveResponse = {
  id: string;
  name: string;
  valid: boolean;
  validation_errors: string[];
};

export type GraphListItem = {
  id: string;
  name: string;
  created_at: string;
};

export type GraphFull = {
  id: string;
  name: string;
  nodes: Record<string, NodeDef>;
  edges: EdgeDef[];
  created_at: string;
  valid: boolean;
  validation_errors: string[];
};

export type RunStartResponse = {
  workflow_id: string;
  graph_id: string;
};

export type RunStatus = {
  status: string | null;
  completed_tasks: number | null;
};
