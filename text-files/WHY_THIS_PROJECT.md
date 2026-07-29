# Why this project? (vs. n8n and other workflow orchestrators)

A short, honest comparison. The goal here is not to claim this project "beats" n8n —
n8n is a mature product with a huge ecosystem — but to be clear about *what is
architecturally different* and *where that difference actually buys something*.

## TL;DR

This is not a "connect 400 SaaS apps" tool. It's a **typed, durable workflow engine**:
every node port is a Pydantic schema, the whole graph is type-checked *before* it runs,
and execution sits on **Temporal**, so runs are durable, resumable, and safely
parallel. The tradeoff is scope: almost no built-in integrations and no mature UI yet.

The bet: n8n-style tools optimize for *breadth of connectors*; this project optimizes
for *correctness and durability of custom logic* — the part that hurts most when a
long-running, branching, human-in-the-loop pipeline fails halfway through.

## Where it genuinely differs

### 1. Durable execution on Temporal (not "run it and hope")
Workflows run as Temporal workflows. That gives — essentially for free — durable state,
deterministic replay, automatic retries with backoff, and real pause/resume with
checkpoints (`soft_pause` drains in-flight work; `force_pause` cancels and re-queues on
resume). A worker crash or a redeploy mid-run doesn't lose the run.

n8n persists executions and can retry, but it is not a deterministic durable-execution
engine — long, stateful, resumable runs are not its core guarantee. Here that guarantee
is the *substrate*, so nested subgraphs, loops, and human-input waits all inherit it.

### 2. Static type-checking of the graph (Pydantic contracts)
Every node declares a `NodeContract`: `input_ports` and `output_slots` are Pydantic
models, not loose JSON. The builder (`base_builder.py`) checks **every edge** for a
schema match before a run starts — a `Collection[IntBox]` slot wired into a
`TriggerOutput` port is a hard build error with a readable message, not a runtime
surprise on item 900 of a batch.

n8n passes arrays of untyped JSON items between nodes; type errors surface *at runtime*,
mid-execution. This is the single biggest day-to-day difference.

### 3. Correctness guarantees most visual tools skip
- **Cycle validation:** loops are real cycles in the graph, validated via `GraphMeta`
  (built on `networkx`). A cycle that isn't properly driven by a loop node
  (`continue→cycle`, `loop←cycle`, `start←outside`, `break→outside`) is rejected at
  build time.
- **Typed, reusable subgraphs:** subgraphs are child workflows with a typed boundary
  (`InternalMapping`), support recursion, and detect self-reference / missing-subgraph
  cycles before running.
- **`map` fan-out:** a `map` node applies a subgraph to every element of a collection as
  *parallel child workflows*, then recomposes results in order — with the element type
  carried through the boundary (`Collection[T]` → `Collection[IntBox]`).

### 4. Human-in-the-loop as a first-class, validated step
User-input nodes park a live workflow awaiting input, re-validate each submission against
the node's `config_schema`, and enforce a bounded retry budget (`MAX_ATTEMPTS`). Crucially
this works **even when the node is nested inside a subgraph** — the child relays the
request up to the root so the attempt budget is enforced once, not multiplied per nesting
level. n8n has Wait/Form nodes, but not this typed-validation-with-retry model.

### 5. AI-native with real observability
LLM nodes call models (via OpenRouter/`pydantic-ai`) with **structured output validated
by Pydantic** and tracing through **Langfuse**. LLM steps are ordinary typed nodes, so
they compose with loops, maps, subgraphs, and human review like any other node.

## Comparison at a glance

| Concern | This project | n8n | Airflow / Prefect | Zapier / Make |
|---|---|---|---|---|
| Execution substrate | Temporal (durable, replay) | In-process + queue mode | Scheduler-driven DAGs | Hosted SaaS |
| Type safety between nodes | Pydantic, checked at build | Untyped JSON items | Python types (code) | None |
| Visual editor | Yes (React Flow, early) | Yes (mature) | Airflow: no; Prefect: limited | Yes (mature) |
| Loops / subgraphs / map | Yes, typed + validated | Yes (untyped) | Loops awkward; sub-DAGs yes | Limited |
| Human-in-the-loop | First-class, validated, nestable | Wait/Form nodes | Not really | Approval steps |
| Durable pause/resume | Yes (checkpointed) | Partial | Partial | No |
| Built-in integrations | ~none (a few demo nodes) | 400+ | Many (data-focused) | 1000s |
| Maturity / ecosystem | Early / bespoke | Mature | Very mature | Mature |

## Positioning vs. code-first durable engines (Trigger.dev, Inngest, Restate)

Market research (mid-2026): the durable-execution space has converged on **code-first**
SDKs — Trigger.dev and Inngest are the developer defaults for web apps, Temporal for
enterprise, Restate the lightweight newcomer. None of them won with a canvas, and
developer criticism of visual builders is consistent: giant JSON flows that can't be
diffed in a PR or unit-tested, "spaghetti workflows" as logic grows. Windmill, the
closest hybrid, succeeds by keeping *code as the primitive* with the UI as a view.

**Honest verdict:** for a developer automating *their own* backend — even with webhook
and HTTP nodes in the palette — writing typed code in those SDKs is better, and it's
not close. They already get compile-time type-checking from TypeScript/mypy, keep git,
tests, and their IDE, and don't learn a graph vocabulary. "Dev authors workflows, then
embeds them in his app" is precisely Trigger.dev's product when the workflows are
static, dev-authored code.

What code-first engines fundamentally *cannot* do is **workflows as data**: every
workflow change is a redeploy. That is the gap this project fits:

1. **Embedded workflow engine.** A developer embeds the *engine* in their product so
   workflows can be created and modified at runtime without redeploys — by the dev via
   the UI, by ops, or by end users (the "embedded Zapier" category). Trigger.dev
   embeds *jobs*; this embeds a *workflow capability*.
2. **LLM-generated workflows.** An agent emits a graph definition; the builder
   type-checks every edge *before* execution. Machine-authored n8n flows or scripts
   fail at runtime, mid-run; here they fail at build with a readable message. A typed,
   cycle-validated, durable substrate is close to the ideal target for LLM-composed
   pipelines, and none of the code-first players offer this today.
3. **Durable human-in-the-loop pipelines** — buildable on raw Temporal but genuinely
   painful; the validated-input-with-retry-budget model (§4 above) is real
   differentiation.

Pitch accordingly: not "instead of writing code" — that fight is lost — but *an
embeddable engine for workflows defined at runtime by non-deployers (users, ops, or
LLMs), with pre-run type-checking as the safety contract.*

## Why not just use Prefect / Airflow / raw Temporal?

- **Prefect** was evaluated and dropped (see `text-files/ideas.txt`): it doesn't support
  shared in-memory references in production, which removed its main advantage for this
  use case.
- **Airflow** is batch-DAG scheduling for data engineers — no visual authoring for
  non-engineers, weak human-in-the-loop, not built for interactive, resumable runs.
- **Raw Temporal** is the engine, not the product. This project is precisely the
  *typed, visual, node-based layer on top of Temporal* — contracts, a builder that
  type-checks graphs, a catalog/palette, subgraphs, and human-input plumbing — so users
  compose durable workflows without writing Temporal code.

## Honest weaknesses (where n8n/others win today)

- **Integrations:** n8n has hundreds of connectors; this has a handful of demo nodes
  (triggers, processors, gate/merger, file/folder, LLM). Breadth is the biggest gap.
- **Maturity:** nodes are still `v1`, under active testing; no marketplace, limited docs,
  small UI. n8n/Zapier are battle-tested with large communities.
- **Ops surface:** running this means running Temporal, a worker, object storage, and a
  DB. n8n is far simpler to stand up for a non-infra user.
- **Triggers/scheduling:** no rich webhook/cron/event trigger ecosystem yet.

## When this project is the better choice

Pick this over n8n when the workflow is **long-running, stateful, branching, and must not
lose progress** — especially AI pipelines that mix LLM steps, loops/maps over data, and
human approval — and when **catching type/shape errors before the run** matters more than
having a pre-built connector for every SaaS app. Pick n8n when you mainly need to glue
many third-party services together quickly with a mature UI. And when the workflow
author *is* the developer deploying the code, pick a code-first SDK (Trigger.dev,
Inngest) instead — this project earns its keep when workflows are data defined at
runtime, not code defined at deploy time.
