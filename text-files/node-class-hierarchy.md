# Node class hierarchy

State after the file/trigger/webhook types refactor (2026-07-29). Generated from the
live registries (`registry` = concrete dev nodes via `@register_node`,
`type_registry` = user-creatable base families via `@register_type`).

Legend per line: `[type: X]` = registered base family key, `[node: y]` = registered
dev node key, `{supported=…, emitted=…}` = file-format claims declared on that class.

```
BaseNode                                            dev/nodes/base.py
│   supported_formats / emitted_formats: list[str] | None = None
│   (None = no claim → the builder's file-format subset check skips the node)
│
├── BaseTriggerNode                    [type: Trigger]         core/trigger.py
│   ├── v1Trigger1                     [node: v1_trigger_1]
│   ├── v1Trigger2                     [node: v1_trigger_2]
│   ├── v1StringTrigger                [node: v1_string_trigger]
│   │
│   └── BaseExternalInputNode          (unregistered marker)   core/external_input.py
│       │   config seeded from outside the graph at run start, re-emitted as-is;
│       │   requires_code=False, validate_config_at_build=False.
│       │   seed_graph / start_run dispatch on this class.
│       ├── BaseWebhookNode            [type: Webhook]
│       │   └── v1WebhookTrigger       [node: v1_webhook_trigger]
│       └── BaseFileNode               [type: FileInput]       file/file.py
│           │   {supported = emitted = [.xls .xlsx .csv .pdf .doc .docx .txt]}
│           │   __init_subclass__: a subclass that sets supported_formats gets
│           │   emitted_formats mirrored (the upload is re-emitted verbatim).
│           │   check_structure: 'default' slot must be the canonical FileRef;
│           │   supported_formats must be a non-empty list of ".ext" strings.
│           ├── v1FileTrigger          [node: v1_file_trigger]   {[.xls .csv .xlsx]}
│           └── BaseFolderNode         [type: FolderInput]     file/folder.py
│               │   seeded schema = FolderRef (Collection[FileRef])
│               └── v1FolderTrigger    [node: v1_folder_trigger] {[.xls .csv .xlsx]}
│
├── BaseProcessorNode                  [type: Processor]       core/processor.py
│   ├── v1Processor1                   [node: v1_proc_1]
│   ├── v1Processor2                   [node: v1_proc_2]
│   ├── v1IntDouble                    [node: v1_int_double]
│   ├── v1Merger                       [node: v1_merger]       core/merger.py
│   │
│   ├── BaseFileProcessorNode          [type: FileProcessor]   file/file.py
│   │   │   {supported=[.csv .xls .xlsx .feather], emitted=[.feather]}
│   │   │   NOT a BaseFileNode: consumes an upstream FileRef, no upload/seeding.
│   │   │   Defaults describe USER nodes: inputs go through load_dataframe,
│   │   │   outputs come back through swap_back as Arrow/feather. Dev leaves
│   │   │   write their own formats and override.
│   │   ├── v1FileFilter               [node: v1_file_filter]          {emitted=[.csv]}
│   │   ├── v1FileGrouper              [node: grouping_forma_sociale]  {emitted=[.xlsx]}
│   │   └── v1FileGroupApply           [node: grouping_apply_decisions]
│   │                                  {supported=[.xls .xlsx], emitted=[.xlsx]}
│   ├── BaseHttpNode                   [type: Http]            special/http.py
│   │   └── v1HttpNode                 [node: v1_http_node]
│   └── BaseLlmNode                    [type: Llm]             special/llm.py
│       │   {supported=[.txt .md .docx .pdf]}  requires_code=False (fixed execute)
│       └── v1LlmProcessor1            [node: v1_llm_proc_1]
│
├── BaseSinkNode                       [type: sink]            core/sink.py
│   ├── v1Sink                         [node: v1_sink]
│   ├── v1SentenceSink                 [node: v1_sentence_sink]
│   ├── v1IntSink                      [node: v1_int_sink]
│   ├── v1IntCollectionSink            [node: v1_int_collection_sink]
│   ├── v1FileHeadSink                 [node: v1_file_head_sink] {supported=[.csv .xls .xlsx .feather]}
│   └── BaseCloudSinkNode              (unregistered marker)
│       │   dest_prefix server-seeded at run start; binds the graph store.
│       ├── v1FileDownloadSink         [node: v1_file_download_sink]
│       └── v1FolderDownloadSink       [node: v1_folder_download_sink]
│
├── BaseGateNode                       [type: Gate]            core/gate.py
│   └── v1Gate                         [node: v1_gate]
├── BaseLoopNode                       [type: Loop]            core/loop.py
│   └── v1Loop                         [node: v1_loop]
│
├── BaseDbQueryNode                    [type: Database]        special/db_query.py
│   ├── ProcessorDbQueryNode           [node: processor_db_query]
│   └── TriggerDbQueryNode             [node: trigger_db_query]     ← MI with BaseTriggerNode
│
├── BaseUserInputNode                  [type: UserInput]       special/user_input.py
│   ├── v1UserInputProc                [node: v1_user_input_multiplier]
│   ├── v1UserInputTrigger             [node: v1_user_input_trigger]           ← MI with BaseTriggerNode
│   └── v1UserInputSentenceTrigger     [node: v1_user_input_sentence_trigger]  ← MI with BaseTriggerNode
│
├── BaseSubgraphNode                   [node: base_subgraph]   special/subgraph.py
│                                      (resolved as "base_subgraph.{subgraph_id}")
├── MapNode                            [node: map_node]        map/map.py
└── SubgraphReferenceNode              [node: subgraph_reference]  map/reference.py
    (map/* are not imported by dev/nodes/__init__.py — they register only when the
    engine/builder imports them)
```

## Design rules the hierarchy encodes

- **External inputs are triggers.** `BaseExternalInputNode(BaseTriggerNode)` gives every
  seeded-input family trigger-ness by single inheritance, so user-created nodes
  (materialized as `type(name, (base,), ns)` — one base, no MI) are real triggers and
  `check_structure` inherits the "no input ports" rule via `super()`.
- **Registered-type keys attach to leaves, not shared markers.** "Webhook" sits on
  `BaseWebhookNode`, not on the external-input marker, so file/folder inputs are not
  subclasses of the Webhook family.
- **File-format claims are class attributes,** overridable per user node
  (`supported_formats` / `emitted_formats` flow: NodeForm → user_nodes API → DB row →
  materialize `ns` → class attr). The graph builder's edge check reads them uniformly:
  on every edge whose schema structurally contains `FileRef`, if both sides claim,
  require `set(upstream.emitted_formats) <= set(downstream.supported_formats)`.
- **Remaining MI (Database/UserInput trigger variants)** is deliberate: those families
  are genuinely dual (processor or trigger shaped) and their trigger leaves are
  dev-only. If they ever become user-creatable as triggers, give them the same
  treatment as external inputs.
