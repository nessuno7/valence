# Valence — Design & Architecture

Internals reference for Valence: a visual workflow engine where users build node-based
pipelines (DAGs) on a React canvas and the backend executes them durably on **Temporal**.
Nodes are typed (Pydantic contracts); edges are validated for schema compatibility before
a run. Two feature lines are live beyond the core engine: **subgraphs** (reusable pipelines
dropped into another graph as a single node, run as a Temporal **child workflow**) and the
**schema / contract creators** — user-authored data schemas and node contracts, persisted
per-user and usable in graphs alongside the developer catalog.

For setup and day-to-day commands, see [README.md](README.md).

---

## Tech stack

- **Backend:** Python 3.11, FastAPI (`app/main.py`, routers under `app/api/routers`),
  Temporal (`temporalio`) for durable workflow execution, SQLAlchemy + Pydantic.
- **Workflow engine:** `app/workflow_engine/` (the heart of the project).
- **Storage:** S3-compatible object store (`app/cloud_storage/object_store.py`) for
  file intermediates and outputs; a relational DB for graphs/subgraphs/runs/schemas/
  contracts/bindings (SQLite via **sync** SQLAlchemy — `app/db/session.py`).
- **Frontend:** React + TypeScript + Vite + React Flow (`frontend/src/`). The node
  palette is generated from the backend catalog — no hand-maintained mirror.
- **Worker:** `app/workflow_engine/worker/run_worker.py` hosts the Temporal worker
  (registers the workflows + activities).

---

## Core concepts & data model

### Nodes (`app/workflow_engine/`)
- **`core/contract.py` — `NodeContract`**: declares a node's typed boundary:
  - `input_ports: dict[str, type[BaseModel]]` — port name → Pydantic schema. ALL
    input ports must be satisfied before a node runs.
  - `output_slots: dict[str, type[BaseModel]]` — slot name → its own schema (slots
    can carry different shapes, e.g. a gate's `geq`/`les`). Single-output nodes use
    `{"default": Model}`. Sinks have `output_slots={}` (no edges out).
  - `config_schema: type[BaseModel] | None` — user-supplied config.
- **`nodes/base.py` — `BaseNode`** (ABC): `parse_inputs`/`parse_config` validate
  against the contract; `execute(inputs, configs)` is the node body; `file_keygen`
  scopes intermediates under `runs/{root_run_id}/…` (see "File scoping" below).
  Carries UI metadata (`category`, `label`, `description`, `config_labels`).
- **Node families** (`app/workflow_engine/nodes/`): `trigger`, `processor`, `gate`,
  `merger`, `loop`, `user_input` (awaits end-user config at run time — `special/
  user_input.py`, `BaseUserInputNode`; NOT the same as user-*defined* nodes),
  `file` (file upload trigger),
  `sink` / cloud sink, `subgraph`. Each concrete node `@register_node("v1_…")`s
  itself into the registry (`nodes/registry.py`, `resolve()` maps type-string →
  class). Developer data schemas register in `schemas/registry.py` (`@register_schema`);
  developer node contracts in `contracts/registry.py`. (The old
  `schemas/common_contracts.py` / `schemas/file_schema.py` are gone — see
  "User-defined schemas & node contracts".)
- **LLM node** (`special/llm.py` — `BaseLlmNode`, kind `Llm`) is deliberately
  **generic and code-free**: it must contain **no user/business logic**. All data
  processing (loading, transforming, filtering, joining) is done by **upstream nodes**
  *before* it runs. The LLM node only flattens its already-resolved inputs into the
  prompt — input dicts inline as JSON, each `FileRef` downloaded and attached as
  `BinaryContent` labeled by filename — runs the agent with the **prompt taken from
  `config`** (not an input port), and emits **exactly** the model's structured output,
  one field per output slot. Because its output is nothing but the LLM's output, a
  single `execute` serves every LLM contract; concrete `v1_*` LLM nodes just set a
  contract. The `output_slots` dict is collapsed into one pydantic-ai `output_type` in
  the llm resolver (`bindings/llm.py`) and read back per slot.
- **Loop nodes** use fixed port names `start` (iter 1) and `loop` (iter ≥2), and
  slots `break`/`continue`. The executor special-cases them (see below).
- **`app/special_function/`** — a vendored business-name grouping (entity
  resolution) library, used by the `grouping_forma_sociale` node to exercise a
  more complex, real-world node beyond the toy `v1_*` examples. It is bundled
  in-tree only for now; **in production this will be published as a separate
  Python package (its own git repo) and imported as a dependency** rather than
  vendored here. Import it lazily inside a node's `execute()` (it pulls in
  polars/rapidfuzz, which must not load in the Temporal workflow sandbox).

### Graph definitions (`core/`)
- **`node.py` — `NodeDef`**: `{id, type, config}`. For a subgraph node,
  `config["subgraph_id"]` points at the referenced subgraph.
- **`edge.py` — `EdgeDef`**: `{from_node_id, from_slot, to_node_id, to_port}`.
- **`graph_def.py` — `GraphDef`** / **`subgraph_def.py` — `SubgraphDef`**: hold
  `nodes: dict[id, NodeDef]` + `edges: list[EdgeDef]`. Helpers: `find_triggers()`
  (nodes with no incoming edge), `next_node_ids()`, `slot_port_map(from,to)`.
- **`SubgraphDef` extras**: `sub_schema: SubgraphSchema` and `mapping:
  InternalMapping` (both resolved by the builder, persisted to DB).
  - `SubgraphSchema.external_input_ports` / `external_output_slots`: the subgraph's
    *boundary* — keyed by the string `"{inner_node_id}.{port_or_slot}"`, value is the
    Pydantic schema.
  - `InternalMapping.internal_input_mapping` / `internal_output_mapping`: maps each
    boundary key `"{inner_node_id}.{port}"` → `InputKey/OutputKey(node_id, port/slot)`,
    i.e. which inner node+port an external port routes to. Also `terminal_outputs`
    (inner sink ids).
- **`graph_meta.py` — `GraphMeta`**: wraps a `GraphDef` into a NetworkX `DiGraph`
  for topology analysis. `find_invalid_cycles()` (called by the builder) flags cycles
  not properly driven by a loop node; also exposes `find_cycles`, `is_acyclic`,
  `descendants`, `topological_layers`.

### Builders (`builders/`)
- **`workflow_builder.py` — `GraphBuilder`** (top-level graph) and
  **`subgraph_builder.py` — `SubgraphBuilder`** (reusable subgraph).
- `validate_with_errors()` collects ALL problems as strings (empty ⇒ valid):
  checks config validity, **edge schema compatibility** (`from` slot schema must be
  the *same object* as `to` port schema), unconnected ports/slots, invalid cycles
  (a cycle is only legal if a loop node properly drives it), and presence of a
  trigger/start and a sink/output.
- **Subgraph boundary inference** (`define_internal_mapping`): any inner port/slot
  with no internal edge becomes an *external* boundary port/slot named
  `"{inner_node_id}.{port}"`. It recurses into nested subgraph nodes (resolving each
  via `_get_subgraph_def`), detects **subgraph cycles** (`SubgraphCycleError`), and
  builds `_all_input_schemas` / `_all_output_schemas` per node (subgraph nodes have
  no `.contract`, so their ports come from the nested boundary). `prune_dead_edges()`
  drops edges pointing at boundary ports that vanished after a subgraph edit.
- **Nested naming**: boundary keys compose left-to-right — a port exposed through two
  levels looks like `"outerNode.innerNode.port"`.

### Catalog (`nodes/catalog.py`)
Introspects the registry + contracts into JSON for the frontend palette
(`GET /node-types`). `build_static_catalog()` is cached (registry never changes at
runtime). `build_dynamic_catalog(user_id)` is rebuilt per request and lists the
user's subgraphs as palette nodes typed `base_subgraph.{subgraph_id}` — their
input/output port *names* come from the saved `InternalMapping` keys
(`"{inner_node_id}.{port}"`). `resolve()` maps that type back to the registered
`base_subgraph` class; the specific subgraph rides in `config["subgraph_id"]`.
`valid: mapping is not None` flags subgraphs last saved invalid.

---

## User-defined schemas & node contracts (the schema / contract creators)

Beyond the developer-registered nodes and schemas, users author their **own** data
schemas and **own** node contracts from the UI. Both are persisted per-user in the app
DB (`MOCK_USER_ID` until real auth lands) and become first-class citizens — a user
schema can be a port type, a user contract can describe a node's boundary — sitting
alongside the developer catalog.

### Schemas (`schemas/` + `builders/schema_builder.py`)
- **Shape**: a schema is `{name, fields}`, `fields` = `{field_name: type_spec}`. A
  `type_spec` is one of: a **scalar** name (`registry.SCALARS`), another **schema name**
  (a reference, dev or user), or a **container** spec
  `{"container": <registry.CONTAINERS>, "arg": <type_spec>}` (nests recursively).
- **API** (`schemas.py`): `POST/GET/PUT/DELETE /schemas`, plus `GET /schemas/validate`
  (whole-namespace scan) and `GET /schemas/invalid` (just the broken names — drives the
  red flagging). `schema_types.py` serves `GET /schema-types` — the catalog the
  type-picker and dependency graph read, split into `developer` / `user` categories
  (ETag/304 supported).
- **Validation (`SchemaBuilder`)**: builds a dependency `DiGraph` (edge = dependency →
  dependent). Three error kinds — *unknown type* (a ref that doesn't resolve), *unknown
  container* / bad spec, and *circular reference* / self-ref.
  - `validate_single_schema(name)` (the create/update path) is **scoped to `name`'s own
    dependency subtree**: it reports errors for `name` and its *ancestors* (the schemas
    it depends on) only. A broken but **unrelated** schema — not a child/ancestor —
    does not flag `name`. (This scoping is what lets broken schemas sit in the DB
    without poisoning later creates.)
  - `get_correct_schemas()` → `(valid, broken)`: broken = anything with a bad spec/ref,
    **plus its descendants**, plus every schema in a cycle. This is the "valid schema
    namespace" that everything else is checked against.
- **Saved-but-invalid**: a create/update whose schema has an *unknown direct ref* is
  rejected (422, not saved); anything else that fails to build (self-ref, cycle, a
  dependency that later broke) is still **saved** and returned `valid: false`, so the
  UI flags it red instead of losing the user's work.
- **Materialization**: `schemas/materialize.py` turns valid schema dicts into live
  Pydantic models; `schemas/catalog.py` caches them per user behind a version key, so
  they rebuild only when the user's schema collection changes.

### Node contracts (`contracts/` + `contracts.py` router)
- **Shape**: `{name, input_ports, output_slots, config_schema}` — `input_ports` /
  `output_slots` are `{port_name: schema_name}`, `config_schema` is a schema name or
  `null`. Every value is a **bare schema name** (dev or user), not a nested spec.
- **API** (`contracts.py`): `POST/GET/PUT/DELETE /contracts` + `GET /contracts/validate`
  (contract name → error list for the broken ones). `contract_types.py` serves
  `GET /contract-types` (developer + user contract catalog for the palette).
- **Validation**: the *only* check is that every port/slot/config name resolves to a
  schema in the **valid namespace** (`get_correct_schemas` — dev schemas + user schemas
  that build). So a contract is invalid **iff it references an unknown schema**, where
  "unknown" also covers a schema that exists but doesn't build, or one that was deleted.
  Like schemas, an unresolved reference is **saved** `valid: false`, not rejected.
- **Materialization**: `contracts/materialize.py` `user_contracts(user_id)` builds and
  caches a user's contracts keyed on **both** the contract *and* schema collection
  versions — a schema edit must invalidate cached contracts, because edge compatibility
  is identity-based (a port's schema must be the *same object* on both ends of an edge).

### Frontend (schema / contract studios)
- `store/useSchemaStore.ts` / `useContractStore.ts` — each holds the list, the full
  catalog, and an `invalid` set/map (rebuilt by the explicit **Validate all** button and
  after a delete). `SchemaWorkspace` / `ContractWorkspace` = list + create/edit form +
  live dependency graph (`SchemaGraph` / `ContractGraph`, React Flow). Broken items are
  flagged **red in both the list and the graph**.
- **Delete cascade**: deleting a schema can strand its dependents (refs now dangle) *and*
  contracts that named it. `useSchemaStore.remove` therefore re-runs the schema scan
  **and** the contract store's `refresh` + `validateAll`, so both studios re-flag the
  newly-broken rows.

---

## Execution (`engine/`)

Two workflow classes, **same scheduling loop**:
- **`executor.py` — `GraphExecutor`**: the ROOT workflow (`run(graph_def, user_id)`).
- **`subgraph_executor.py` — `SubgraphExecutor`**: a subgraph run as a CHILD
  workflow (`run(subgraph_def, subgraph_inputs, previous_subgraphs, user_id,
  root_node_id)`).

### Scheduling loop (both executors)
Not a topological sort — a readiness-driven async loop:
1. Seed `inputs[trigger.id] = {}` for triggers; seed `_required_ports[node]` (a
   normal node's = its contract input ports; a subgraph node's = the nested
   subgraph's `internal_input_mapping.keys()`).
2. A node is **ready** when `_required_ports[node].issubset(inputs[node])`.
3. Each ready node is wrapped in an `asyncio.Task`:
   - subgraph node → `start_child_workflow(SubgraphExecutor.run, …)` (child handle
     tracked; `ParentClosePolicy.REQUEST_CANCEL` so a **failing** root cleans up its
     still-running siblings — see "Stopping a run" for the full cancel/terminate story);
   - loop node → `node_runner` with `loop_count`;
   - user-input node → `_await_input` (blocks on a `provide_input` signal);
   - else → `node_runner` activity.
4. `workflow.wait(FIRST_COMPLETED)` (also races a force-pause waiter). On completion,
   map the finished node's `output` to downstream ports via `slot_port_map`, merge
   into `inputs[to_node]`, and enqueue newly-ready nodes. Loops are special-cased
   (re-enqueued on any input; `loop` input is popped each iteration so they
   hot-restart). Loop until no ready/pending tasks remain.

### node_runner (`activities/node_runner.py`)
The activity that actually runs a node: `resolve(type)()`, sets `_run_id`, calls
`execute`. `ValidationError` and missing-object `ClientError` → non-retryable
`ApplicationError`; transient storage errors retry (max 3 attempts).

**Async vs sync `execute` (event-loop safety).** `node_runner` is an **async**
activity, so it runs on the worker's single event loop alongside every other
concurrent node activity — a blocking call inside it would stall all of them (the
`activity_executor` thread pool only covers *sync* `def` activities, and
`node_runner` is `async def`). Rather than make each node remember
`asyncio.to_thread`, the choice is **centralised in `node_runner`**: it inspects the
node's `execute` and dispatches accordingly —
- **`async def execute`** → awaited directly on the loop. Use for I/O-bound nodes
  that `await` (the LLM node's `agent.run`, a future async DB driver). These get
  cheap concurrency — many can wait on the network at once on one loop.
- **plain `def execute`** → offloaded via `asyncio.to_thread`. Use for blocking /
  CPU-bound work (boto3, pandas/polars, a sync DB driver). The thread keeps the loop
  free so concurrent nodes (map fan-out, parallel branches) aren't serialized.

So a node author's *only* responsibility is writing `def` vs `async def`; there is
no per-node `to_thread` to forget. The file/tabular nodes are plain `def`; the LLM
node is `async def`; trivial nodes that only parse+emit (file/folder triggers) stay
`async def` (no thread hop needed). Concurrency is bounded by
`max_concurrent_activities` (20), which sits under `to_thread`'s default pool, so no
extra tuning is required.

### Pause / resume / cancel / terminate
- **soft pause**: stop launching new tasks, let in-flight finish.
- **force pause**: cancel in-flight activity tasks, re-queue them, park until resume.
  Child workflows are signalled (not cancelled directly).
- Pause/resume/force-pause propagate to children via the stored `_child_handles`
  (each level relays the signal to its own children — `base_executor.py`).

### Stopping a run — cancel vs terminate (two different guarantees, by design)
There are two stop buttons and they are **not** interchangeable:
- **cancel** (`/cancel` → `handle.cancel()`, cooperative): tears down the **entire
  tree**. The SDK raises `CancelledError` into the awaited `_await_child` handles, which
  propagates the cancel into each child; every child then cancels *its* children. No
  manual relay and no child bookkeeping needed — structured concurrency does it. This is
  the way to stop a run cleanly.
- **terminate** (`/terminate` → `handle.terminate()`, forceful): a hard, server-side
  kill of **that one workflow only**. It is the escape hatch for a wedged run that won't
  cancel cooperatively. Because the terminated workflow's code never runs again, nothing
  inside it can relay a stop to its children, and Temporal's `ParentClosePolicy` fires
  only on Completed/Failed/Timed-out — **not** on terminate. So terminating a root leaves
  its subgraph/nested child workflows **running (orphaned)**. This is intentional: the
  only thing that could reach the children is code *outside* the dead workflows, and the
  forceful path deliberately skips all cooperative teardown. **If you want the whole tree
  to stop, use cancel; reach for terminate only when cancel can't.**

### Subgraph input/output wiring (the child-node boundary)
- **Into a child**: the parent passes `inputs[subgraph_node_id]` as `subgraph_inputs`.
  Its keys are boundary names `"{inner_node_id}.{port}"` (because the parent's edges
  target those catalog port names, and `_required_ports` expects them). The child's
  `run()` does: `input_key = mapping.internal_input_mapping["{inner}.{port}"]` then
  `inputs[input_key.node_id][input_key.port] = data` — routing each external input to
  the correct inner node+port. Nesting composes the same way.
- **Out of a child**: the child returns
  `{"output": workflow_output, "message": sink_payloads, "updated_subgraph_list":
  previous_subgraphs}`. `output` is keyed by boundary slot `"{inner}.{slot}"`; the
  parent maps those onward. Inner sink payloads are surfaced to the user prefixed by
  the subgraph node id (`"{subgraph_node_id}.{inner_sink_id}"`).
- **`previous_subgraphs`** is a cache of already-fetched `SubgraphDef`s threaded
  through the tree so nested subgraphs aren't re-fetched from the DB.
- **User input inside a subgraph**: the child relays a
  `subgraph_input` signal up to the ROOT, which runs the single 3-attempt validation
  loop and signals the validated config back down via `provide_input`. The root keys
  these awaiting requests by `root_node_id` (a `deque` queue).

### File scoping (important subtlety)
All file intermediates live under `runs/{ROOT_run_id}/…` — the SAME prefix at every
nesting level (set via `_run_id`, threaded into `file_keygen`). Only the ROOT cleans
up (`cleanup_run_files`); child `_cleanup_files()` is a deliberate no-op, otherwise a
file produced inside a child and read by a parent sink would be deleted too early.

---

## API (`app/api/routers/`)
- `graphs.py` — CRUD + validate top-level graphs.
- `subgraphs.py` — CRUD + validate subgraphs (persists `mapping`).
- `node_types.py` — serves the node catalog (static + dynamic/subgraph palette).
- `schemas.py` / `schema_types.py` — user schema CRUD + validate, and the
  developer/user schema catalog (see "User-defined schemas & node contracts").
- `contracts.py` / `contract_types.py` — user node-contract CRUD + validate, and the
  developer/user contract catalog.
- `workflow_runs.py` — start/query/pause/resume/cancel/terminate runs, `provide_input`,
  status; reads live state from the workflow `status()` query and terminal state from
  Temporal.
- `cloud_files.py` — file upload/download (presigned), backs file trigger/sink nodes.
- `resources/` — credential/binding CRUD, one sub-router per kind, all mounted under
  `/resources` (`db-connections`, `cloud-services`, `langfuse-projects`,
  `graph-defaults`). See "Resource bindings" below.
- DB access via `app/db/repositories/` (`graphs`, `subgraphs`, `workflow_runs`,
  `cloud_files`, `schemas`, `contracts`, …); models in `app/db/models.py`.

### Triggering a run via webhook (`external_inputs` + HMAC signature)
`POST /runs/?graph_id=…` starts a run. Two shapes:
- **UI-triggered** — empty body / no `external_inputs`. Unchanged; no signature required.
- **Webhook-triggered** — body `{"external_inputs": {node_id: payload}}`. Each payload
  seeds an `ExternalInput` node (`v1_webhook_trigger`, `nodes/core/external_input.py`)
  right before the run starts; the node re-emits it on its `default` slot. File/folder
  inputs do **not** use this path — they go through the presigned upload flow
  (`cloud_files.py`) so the `FileRef` is server-verified.

**Signing.** Any request carrying a non-empty `external_inputs` must be authenticated —
a `graph_id` is not a secret. The caller signs the **raw request body** and sends:

```
X-Signature: sha256=<hex HMAC-SHA256(webhook_secret, raw_body)>
```

The server recomputes and compares in constant time
(`app/core/security.py: verify_webhook_signature`). Missing/invalid signature — or a
graph with no stored secret — returns **403**. Sign the exact bytes you POST (don't let
a client re-serialize the JSON after signing).

**The secret.** Each graph gets a `webhook_secret` auto-generated at creation, returned
**once** in the `POST /graphs/` response. It's stored encrypted at rest
(`GraphDefinition.webhook_secret`, via `core/security.encrypt`) and never returned again;
GET/list never expose it. No rotation endpoint — recreate the graph to re-key. Signature
verification is signature-only (no timestamp/replay window yet).

## Frontend (`frontend/src/`)
- `nodes/catalog.ts` — `NodeSpec` shape (mirrors backend catalog JSON).
- `nodes/PipelineNode.tsx` — renders a node with its input/output handles.
- `components/` — `Palette`, `Canvas`, `NodeConfigForm`, `RunControls`, `InputModal`
  (user-input prompts), `ValidationErrors`, `FileUploadField`, `GraphActions`,
  `RightPanel`, etc.
- **Schema / contract studios** — `SchemaWorkspace` + `SchemaForm` + `SchemaGraph`, and
  `ContractWorkspace` + `ContractForm` + `ContractGraph`; broken items flag red in both
  the list and the dependency graph.
- `store/` — `useGraphStore.ts` (graph state), `useSchemaStore.ts` / `useContractStore.ts`
  (schema/contract studios, with delete-triggered re-validation). `api/client.ts` +
  `api/types.ts` — backend client.

---

## Testing

- Tests: `tests/` — graph/run engine (`test_graph_builder.py`,
  `test_workflow_integration.py`, `test_graphs_api.py`, `test_subgraphs.py`,
  `test_runs_api.py`, `test_repositories.py`, `test_terminal_status.py`), bindings
  (`test_bindings.py`, `test_db_node.py`, `test_cloud_bindings.py`), and the schema/
  contract creators (`test_schemas_api.py`, `test_schema_catalog.py`,
  `test_nested_schemas.py`, `test_contracts_api.py`, `test_map.py`). Shared fixtures in
  `conftest.py` / `helpers.py`.
- **Two test styles**: most suites are self-contained (in-memory SQLite + mocked
  Temporal via the `client` fixture — no Docker). The schema/contract suites are
  **live-HTTP**: they hit a running server (`SCHEMA_API_URL`, default
  `http://localhost:8000`) and mutate the **real dev DB** — start the app first or they
  skip. They deliberately **leave their rows** (valid and invalid) in the DB so the
  frontend has data to show, broken ones flagged red.
- `make venv-test` runs the whole suite in `.venv` and **resets the app DB first**
  (`db-reset` in the container) so the live tests start clean — it wipes ALL app data
  (graphs, schemas, contracts). Use plain `pytest`/`.venv/bin/pytest` to run without the
  reset.

### Profiling a run's RAM + wall-time (`make worker-stats`)

`scripts/measure_workflow_ram.py` (target: `make worker-stats`) measures what a run
actually costs. It drives a run over the HTTP API exactly like the frontend
(`POST /runs` + poll status), then reads memory from **cgroup v2** counters around it —
so the numbers come from the containers that do the work, not from this script. Runs on
the **host** with the stack up.

- `make worker-stats` — builds a demo file pipeline (`v1_file_trigger` →
  `v1_file_head_sink`), uploads a CSV (presign → PUT → complete), and runs it.
- `make worker-stats graph_id=<id>` — runs an existing, ready-to-run graph (e.g. one a
  live-HTTP test left in the DB). A file graph must already have its file uploaded.

Method: one **warm-up** run loads the one-time imports (pandas/pyarrow, ~230 MiB that
stay resident for the worker's life and are shared by every node — so they're *excluded*
from the figures), then three measured runs report the **marginal** cost and the median.

**What's counted.** The worker's own delta is read from *inside* the
`ai-pipeline-worker` cgroup (`/sys/fs/cgroup/memory.current`). Because a **code/user
node** runs its code in a **separate `sandbox-<uuid>` container** (`docker run -m 256m`
on the host daemon — see `_sandbox.run_sandbox`), its RAM is *not* in the worker's
cgroup. The sampler therefore also polls live `sandbox-*` containers each tick and sums
the worker with every **co-resident** sandbox, keeping the **max over the run** — the
peak RAM actually resident at one instant. Sequential nodes (each spawning a short-lived
sandbox in turn) are correctly counted as one-at-a-time, not summed. `total` is reported
with its worker/sandbox split at that peak instant.

Caveats: wall-time is end-to-end (includes Temporal scheduling latency, and for code
nodes the dominant cost is the per-node `docker run` cold start, not compute); RAM is
sampled (default 50 ms), so a sandbox that allocates and frees between ticks can be
undersampled — lower `--interval` for very short nodes.

---

## Resource bindings (credentials) & the demo databases

**Binding kinds & endpoints.** A binding is a stored, Fernet-encrypted credential a node
resolves at run time. Each kind is a sub-router under `/resources` (see `app/api/routers/
resources/`), all with the same `POST` (register) / `GET` (list — metadata only, never
the secret) / `DELETE` shape:

| kind | endpoint | used by |
|------|----------|---------|
| DB connection | `/resources/db-connections` | `db_query` node |
| cloud service (S3/bucket) | `/resources/cloud-services` | file / cloud-sink nodes |
| Langfuse project | `/resources/langfuse-projects` | LLM node observability |
| graph defaults | `/resources/graph-defaults` | default binding per graph |

At run time a node's `ResourceRef` → resolver registry → a live, per-`conn_id`-cached
pooled `Engine`/client. Secrets are stored **Fernet-encrypted** and never returned by the
API — needs a valid `CREDENTIALS_ENCRYPTION_KEY` in `.env`.

### Seeding commands (Makefile)

| command | what it does |
|---------|--------------|
| `make start-test-db` | stand up a Postgres + a MySQL demo DB, seed each, register **both as `db` bindings** |
| `make terminate-test-db` | remove both demo DB containers + their bindings |
| `make seed-all` | `start-test-db` **plus** register the non-default cloud (MinIO bucket) bindings |
| `make terminate-all` | inverse of `seed-all` (demo DBs + db bindings, then the cloud bindings) |
| `make db-reset` | ⚠ drop + recreate the whole app DB (all graphs/schemas/contracts/runs) |

`start-test-db` / `terminate-test-db` are now driven by `scripts/start_test_db.sh` /
`terminate_test_db.sh` (config via `TEST_DB_*` / `TEST_DB2_*` env vars, defaulted in the
script); the cloud bindings are seeded by `scripts/seed_cloud_services.py`. The demo DBs
exercise the binding chain across **two dialects**; both containers join the app's docker
network, so the worker reaches them by hostname (the binding's `host` *is* the container
name).

### DB 1 — Postgres (`sales-db`)
Binding **"Sales Prod"** · dialect `postgresql` (`postgresql+psycopg2`) · host
`sales-db` · port `5432` · db `sales` · user `sales_user` / `sales_pw`.

Table **`sales`**:

| column    | type                        |
|-----------|-----------------------------|
| `id`      | `SERIAL PRIMARY KEY`        |
| `product` | `TEXT NOT NULL`             |
| `amount`  | `NUMERIC NOT NULL`          |

Seed rows: `('widget',19.99)`, `('gadget',49.50)`, `('gizmo',12.00)`, `('sprocket',7.25)`.

### DB 2 — MySQL (`inventory-db`)
Binding **"Inventory Prod"** · dialect `mysql` (`mysql+pymysql`) · host `inventory-db`
· port `3306` · db `inventory` · user `inv_user` / `inv_pw` (root `inv_root_pw`).

Table **`inventory`**:

| column      | type                          |
|-------------|-------------------------------|
| `id`        | `INT AUTO_INCREMENT PRIMARY KEY` |
| `warehouse` | `VARCHAR(64) NOT NULL`        |
| `item`      | `VARCHAR(64) NOT NULL`        |
| `quantity`  | `INT NOT NULL`                |

Seed rows: `('north','bolts',1200)`, `('north','nuts',3400)`, `('south','washers',560)`, `('east','screws',890)`.

> These are the same dialects shipped as sync drivers in `requirements.txt`
> (`psycopg2-binary`, `pymysql`) and allow-listed in `app/db/enums.py` `Dialect`.
> Passwords are stored **Fernet-encrypted** in the credential store — needs a valid
> `CREDENTIALS_ENCRYPTION_KEY` in `.env`.

### Running it
```bash
make up               # app + worker + temporal + minio must be running first
make seed-all         # both demo DBs + db bindings + cloud (bucket) bindings
#   (or `make start-test-db` for just the two DB bindings)
# ... build a graph with a DB node, attach a binding, run it ...
make terminate-all    # (or `make terminate-test-db`)
```

### Binding tests (pytest)

Three test files cover the binding path, all **self-contained** (in-memory SQLite,
mocked Temporal — no Docker, no real Postgres/MySQL needed):

- **`tests/test_bindings.py`** — the credential store (encrypt/decrypt round-trip,
  secret never leaves the server), the resolver registry (existence check, kind
  dispatch, per-`conn_id` engine caching), and builder validation (rejects a binding
  pointing at a missing/undeclared/kind-mismatched credential).
- **`tests/test_db_node.py`** — end-to-end check of the `demo_db_query` node: seeds a
  150-row `sales(name, sales)` SQLite table, runs a query directly for the ground
  truth, then runs the *same* query through the node (its `db` binding pointed at that
  engine) and asserts the node's answer matches byte-for-byte.
- **`tests/test_cloud_bindings.py`** — the cloud-service (S3/bucket) binding path: same
  credential-store + resolver checks for the object-store kind used by file/cloud-sink
  nodes.

Run them:
```bash
make venv-test                          # whole suite in .venv (resets the app DB first)
.venv/bin/pytest tests/test_db_node.py tests/test_bindings.py tests/test_cloud_bindings.py -v
make test                               # whole suite inside the app container
```
A valid `CREDENTIALS_ENCRYPTION_KEY` must be set (the Makefile test targets provide
one) so Fernet can build.
