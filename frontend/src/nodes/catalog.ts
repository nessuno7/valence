// Hard-coded mirror of app/workflow_engine/nodes/* registrations.
// The frontend must emit the exact `type` string the backend's `resolve()` knows.

export type Category = "trigger" | "processor" | "gate" | "merger" | "sink";

export type ConfigField =
  | { kind: "int"; name: string; label: string; default?: number }
  | { kind: "float"; name: string; label: string; default?: number }
  | { kind: "string"; name: string; label: string; default?: string };

export type NodeSpec = {
  type: string;             // backend type string (e.g. "v1_trigger_1")
  category: Category;
  label: string;            // shown in palette / on node
  description: string;
  inputs: string[];         // input port names, in display order
  outputs: string[];        // output slot names, in display order
  configFields: ConfigField[];
};

export const NODE_CATALOG: NodeSpec[] = [
  {
    type: "v1_trigger_1",
    category: "trigger",
    label: "Trigger: str+int",
    description: "Emits { number, name }.",
    inputs: [],
    outputs: ["default"],
    configFields: [],
  },
  {
    type: "v1_trigger_2",
    category: "trigger",
    label: "Trigger: int-list",
    description: "Emits { items: int[] }.",
    inputs: [],
    outputs: ["default"],
    configFields: [],
  },
  {
    type: "v1_proc_1",
    category: "processor",
    label: "Processor: str+int",
    description: "Doubles number, prefixes name.",
    inputs: ["default"],
    outputs: ["default"],
    configFields: [],
  },
  {
    type: "v1_proc_2",
    category: "processor",
    label: "Processor: int-list",
    description: "Doubles every item.",
    inputs: ["default"],
    outputs: ["default"],
    configFields: [],
  },
  {
    type: "v1_gate",
    category: "gate",
    label: "Gate",
    description: "Routes to 'geq' if number > condition else 'les'.",
    inputs: ["default"],
    outputs: ["geq", "les"],
    configFields: [
      { kind: "int", name: "condition", label: "Condition (threshold)", default: 0 },
    ],
  },
  {
    type: "v1_merger",
    category: "merger",
    label: "Merger",
    description: "Merges str+int and int-list streams.",
    inputs: ["str_int", "int_list"],
    outputs: ["default"],
    configFields: [],
  },
  {
    type: "v1_sink",
    category: "sink",
    label: "Sink",
    description: "Terminal node — prints to backend stdout.",
    inputs: ["default"],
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

export const CATEGORY_ORDER: Category[] = ["trigger", "processor", "gate", "merger", "sink"];

export const CATEGORY_COLORS: Record<Category, string> = {
  trigger: "#2f855a",
  processor: "#2b6cb0",
  gate: "#b7791f",
  merger: "#6b46c1",
  sink: "#c53030",
};
