# Future flags — deferred issues (do not fix yet)

Logged 2026-06-10 from the Task 1 follow-up. These are **not bugs to fix now** —
they're known issues to revisit. Numbering matches the Task 1 review report.

> Note: instruction said `text-file/future-flags.md`; the actual directory in the
> repo is `text-files/` (plural), so this lives at `text-files/future-flags.md`.

---

## 12 — Status-query → signal race in the input endpoint

**Plain English:** The `/runs/{id}/input` endpoint first *queries* the workflow to
check the node is awaiting (returns 409 if not), then *signals* the value in a
second call. Between those two calls the node could stop awaiting (e.g. a
force-pause cancels it, or another submission lands). So the 409 check can pass
and the signal still arrive a moment too late.

**Why it's OK for now / why flagged:** It's harmless because the workflow-side
guard (`provide_input` only stores the value `if node_id in self._awaiting`) is the
real lock — a late signal is silently dropped. The race only affects whether the
*user sees* a clean 409 vs an apparent success that did nothing. Flagged so nobody
"simplifies" the in-workflow guard away thinking the endpoint check is sufficient.

**Location(s):**
- `app/api/routers/workflow_runs.py` — `provide_input` endpoint (the `_resolve_query`
  status check followed by `handle.signal(GrapExecutor.provide_input, ...)`).
- `app/workflow_engine/engine/executor.py` — `provide_input` signal guard (`if node_id in self._awaiting`).

---

## 13 — `provide_input` silently drops non-awaiting submissions (no observability)

**Plain English:** When the workflow receives an input for a node that isn't
currently asking, it just ignores it — no log, no metric, no trace. That's the
correct behavior, but if a client ever submits to the wrong node id, or submits
twice, there is no signal anywhere that it happened, which will be painful to
debug later.

**Why flagged:** Functionally fine; it's an operability gap. A one-line
`workflow.logger.warning(...)` in the `else` path would make stray/duplicate
submissions visible without changing behavior.

**Location(s):**
- `app/workflow_engine/engine/executor.py` — `provide_input` signal handler
  (the implicit no-op when `node_id not in self._awaiting`).

---

## 14 — Snapshot semantics of `inputs` at task-creation time

**Plain English:** When a user-input node is scheduled, the executor records the
node's *current* incoming payload (`self._awaiting[node_def.id] = inputs.get(node_def.id, {})`)
and later passes `inputs.get(node_def.id, {})` to the activity. This relies on the
incoming inputs being complete and final at the moment the node is scheduled.
Today that's guaranteed (a node only becomes "ready" once all its required input
ports are filled), so the snapshot is correct.

**Why flagged:** It's a hidden assumption, not a current bug. If the scheduling
rule ever changes (e.g. nodes scheduled before all ports arrive, or inputs mutated
after scheduling), the payload shown to the user and the payload passed to the
activity could diverge from each other or from the final state. Worth an explicit
comment / invariant check if scheduling is ever reworked.

**Location(s):**
- `app/workflow_engine/engine/executor.py` — `run()` user-input scheduling branch
  (`self._awaiting[node_def.id] = inputs.get(node_def.id, {})`) and `_await_input`
  (`args=[node_def, inputs.get(node_def.id, {})]`).

---
