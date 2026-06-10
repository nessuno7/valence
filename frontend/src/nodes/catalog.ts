// Hard-coded mirror of app/workflow_engine/nodes/* registrations.
// The frontend must emit the exact `type` string the backend's `resolve()` knows.

export type Category = "trigger" | "processor" | "gate" | "loop" | "merger" | "sink";

export type ConfigField =
  | { kind: "int"; name: string; label: string; default?: number }
  | { kind: "float"; name: string; label: string; default?: number }
  | { kind: "string"; name: string; label: string; default?: string };

// Each port carries a schema = the shape of the payload that flows through it.
// Mirrors the backend's input_ports/output_schema Pydantic models in
// app/workflow_engine/schemas/common_contracts.py.
export type SchemaField = { name: string; type: string };
export type Port = { name: string; fields: SchemaField[] };

// Reusable schema shapes (one definition, referenced from many ports).
const TriggerOutput: SchemaField[] = [
  { name: "number", type: "int" },
  { name: "name", type: "str" },
];
const IntListData: SchemaField[] = [{ name: "items", type: "list[int]" }];
const SinkOutput: SchemaField[] = [];

export type NodeSpec = {
  type: string;             // backend type string (e.g. "v1_trigger_1")
  category: Category;
  label: string;            // shown in palette / on node
  description: string;
  inputs: Port[];           // input ports, in display order
  outputs: Port[];          // output slots, in display order
  configFields: ConfigField[];
};

export const NODE_CATALOG: NodeSpec[] = [
  {
    type: "v1_trigger_1",
    category: "trigger",
    label: "Trigger: str+int",
    description: "Emits { number, name }.",
    inputs: [],
    outputs: [{ name: "default", fields: TriggerOutput }],
    configFields: [],
  },
  {
    type: "v1_trigger_2",
    category: "trigger",
    label: "Trigger: int-list",
    description: "Emits { items: int[] }.",
    inputs: [],
    outputs: [{ name: "default", fields: IntListData }],
    configFields: [],
  },
  {
    type: "v1_proc_1",
    category: "processor",
    label: "Processor: str+int",
    description: "Doubles number, prefixes name.",
    inputs: [{ name: "default", fields: TriggerOutput }],
    outputs: [{ name: "default", fields: TriggerOutput }],
    configFields: [],
  },
  {
    type: "v1_proc_2",
    category: "processor",
    label: "Processor: int-list",
    description: "Doubles every item.",
    inputs: [{ name: "default", fields: IntListData }],
    outputs: [{ name: "default", fields: IntListData }],
    configFields: [],
  },
  {
    type: "v1_gate",
    category: "gate",
    label: "Gate",
    description: "Routes to 'geq' if number > condition else 'les'.",
    inputs: [{ name: "default", fields: TriggerOutput }],
    outputs: [
      { name: "geq", fields: TriggerOutput },
      { name: "les", fields: TriggerOutput },
    ],
    configFields: [
      { kind: "int", name: "condition", label: "Condition (threshold)", default: 0 },
    ],
  },
  {
    type: "v1_loop",
    category: "loop",
    label: "Loop: int-list",
    description:
      "Routes to 'break' when sum(items) > condition or iters > max_iters, else 'continue'.",
    inputs: [
      { name: "start", fields: IntListData },
      { name: "loop", fields: IntListData },
    ],
    outputs: [
      { name: "continue", fields: IntListData },
      { name: "break", fields: IntListData },
    ],
    configFields: [
      { kind: "int", name: "condition", label: "Condition (sum threshold)", default: 100 },
      { kind: "int", name: "max_iters", label: "Max iterations", default: 10 },
    ],
  },
  {
    type: "v1_merger",
    category: "merger",
    label: "Merger",
    description: "Merges str+int and int-list streams.",
    inputs: [
      { name: "str_int", fields: TriggerOutput },
      { name: "int_list", fields: IntListData },
    ],
    outputs: [{ name: "default", fields: TriggerOutput }],
    configFields: [],
  },
  {
    type: "v1_sink",
    category: "sink",
    label: "Sink",
    description: "Terminal node — prints to backend stdout.",
    inputs: [{ name: "default", fields: TriggerOutput }],
    outputs: [],
    configFields: [],
  },
];

export const NODE_SPEC_BY_TYPE: Record<string, NodeSpec> = Object.fromEntries(
  NODE_CATALOG.map((s) => [s.type, s]),
);

export function getSpec(type: string): NodeSpec | undefined {
  return NODE_SPEC_BY_TYPE[type];
}

export const CATEGORY_ORDER: Category[] = ["trigger", "processor", "gate", "loop", "merger", "sink"];

export const CATEGORY_COLORS: Record<Category, string> = {
  trigger: "#2f855a",
  processor: "#2b6cb0",
  gate: "#b7791f",
  loop: "#0d9488",
  merger: "#6b46c1",
  sink: "#c53030",
};
