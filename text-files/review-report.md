# Review Report — user-input implementation, error-handling plan, file-upload node design

Generated 2026-06-10 ~13:10 by Claude (autonomous read-only session).
Scope reviewed: uncommitted diff on `app/api/routers/workflow_runs.py`, `app/workflow_engine/engine/executor.py`, `app/workflow_engine/core/node.py`, `app/workflow_engine/nodes/base.py`, `app/workflow_engine/nodes/__init__.py` (vs commit `4380506`), plus `text-files/errorfix-notes.txt`.

---

## Task 1 — Review of the new real-time user-input implementation

Verdict: the architecture is right (per-node await task in `_pending`, guarded signal, 409 in the router), but the current code **cannot run end-to-end**. There are 4 crash-on-first-use bugs, 2 logic bugs that silently defeat the feature, and several fragilities.

### Blockers (will crash)

1. **`executor.py` `__init__` — `self._awaiting: list[str]` is an annotation, not an assignment.**
   The attribute is never created, so the *first* `status()` query, `provide_input` signal, or `run()` scheduling of a user node raises `AttributeError: _awaiting`. Since `status()` is polled every 1s by the frontend, every run dies at the first poll.
   *Fix:* `self._awaiting: list[str] = []` (better: a dict — see issue 8).

2. **`executor.py` `_await_input` — `except e as ValidationError:` is inverted except syntax.**
   Python parses it, but on a validation failure it evaluates `e` (undefined) → `NameError`, killing the task and the workflow. Additionally `ValidationError` is **not imported** in executor.py, so even the corrected form would `NameError`.
   *Fix:* `from pydantic import ValidationError` at top (inside the `imports_passed_through` block) and `except ValidationError as e:`.

3. **`executor.py` `_await_input` — `resolve(node_def.type).get_config_schema.model_validate(config)`.**
   `resolve()` returns the *class*; `get_config_schema` is an unbound instance method, so this calls `.model_validate` on a function object → `AttributeError`. Nothing is ever validated.
   *Fix:* `resolve(node_def.type).contract.config_schema.model_validate(config)` (no instance needed).

4. **`executor.py` `_await_input` — `self._awaiting.pop(node_def.id)` on a `list`.**
   `list.pop()` takes an integer index; passing a node-id string raises `TypeError`. So even with 1–3 fixed, the happy path crashes immediately after a valid input arrives.
   *Fix:* `self._awaiting.remove(node_def.id)` — or make `_awaiting` a dict and `pop` becomes valid (see issue 8).

### Logic bugs (silent wrong behavior)

5. **`core/node.py` — `NodeDef.update_config` assigns a local, not the field.**
   ```python
   def update_config(self, new_config):
       config = new_config        # local var, discarded
   ```
   The NodeDef is never mutated → **the user's input is silently thrown away** and the activity runs with the config stored at save time. This single line defeats the entire feature even if everything else worked.
   *Fix:* `self.config = new_config` — or drop the method and use `node_def.model_copy(update={"config": config})` in the executor (cleaner: avoids mutating the object shared with `graph_def.nodes` / `_pending`).

6. **`executor.py` `_await_input` — the retry loop can't actually retry, and can't succeed cleanly.**
   Two intertwined problems:
   - `try_again` is never set to `False`, so after a *successful* validation the loop runs again; `wait_condition` returns instantly (the key is still in `_provided_inputs`), it re-validates, then tries to remove the node from `_awaiting` a second time → crash (or duplicate-handling weirdness).
   - On a *failed* validation the bad value is left in `_provided_inputs`, so the next `wait_condition` also returns instantly with the **same** bad value. The "3 attempts" burn in microseconds; the user is never re-prompted.
   *Fix:* on success `break`; on failure `self._provided_inputs.pop(node_def.id)` so the wait genuinely blocks until a *new* submission (and keep the node in `_awaiting` so the UI keeps asking, only removing it on success).

### Integration gaps (pre-existing paths that now break)

7. **Force-pause while a user node is waiting fails the whole workflow.**
   The force-pause cancel loop (`executor.py`, `run()`) only catches `ActivityError`. Cancelling an `_await_input` task that is still parked at `wait_condition` raises plain `asyncio.CancelledError`, which propagates out of `await task` and out of `run()` → workflow ends CANCELED instead of pausing.
   *Fix:* add `except asyncio.CancelledError: pass` alongside the `ActivityError` handler. Also wrap the wait in `try/finally` to remove the id from `_awaiting`, otherwise after resume the node is re-queued and appended to `_awaiting` **again** (duplicate entries in the list; `remove()` later deletes only one).

8. **`awaiting_input` exposes ids only — the stated UX is impossible.**
   The product requirement was "the input *to* the node is printed to the frontend, then the user types a value accordingly". `status()` returns `"awaiting_input": self._awaiting` (a list of ids); the incoming payload (e.g. the int list reaching `v1_user_multiplier`) is never exposed, so the frontend has nothing to print. The router also does `status.get("awaiting_input", {})` (dict default) against a list value — works by accident for `in`/`list()`, but the type story is incoherent.
   *Fix:* make `_awaiting` a `dict[str, dict]`: `self._awaiting[node_def.id] = inputs.get(node_def.id, {})` at schedule time. List→dict also makes the existing `pop(node_def.id)` and the router's `{}` default correct as written.

### Fragile / minor

9. `executor.py` `_await_input`: `if tries >= 3:` hardcodes 3 next to `self.MAX_ATTEMPTS` — drift waiting to happen. Use the constant.
10. `executor.py`: after max validation failures it re-raises raw `ValidationError` out of the workflow. That fails the run with an opaque error; should become a structured `ApplicationError` (ties into Task 2's taxonomy — e.g. `type="UserInputInvalid"`, details = node id).
11. `nodes/user.py` `v1UserTrigger.execute(self, configs, inputs={})` inverts the base-class parameter order `(inputs, configs)`. It only works because `node_runner` calls with keywords. Any positional call (tests, future runner change) silently swaps the dicts. Align with the base signature.
12. Router `provide_input`: the status-query→signal sequence has a benign race (node can stop awaiting between the two). Harmless because the workflow-side guard re-checks, but worth a comment so nobody "simplifies" the guard away.
13. `provide_input` signal silently drops not-awaiting submissions. Combined with the router 409 that's acceptable; consider a `workflow.logger.warning` for observability.
14. `inputs.get(node_def.id, {})` in `_await_input` is read at task creation; fine today because a user node is only scheduled when its ports are satisfied, but if scheduling ever changes, snapshot semantics should be re-checked.

---

## Task 2 — Error-handling pipeline: evaluation of `errorfix-notes.txt` + revised plan

### Verdict on the notes (Option B, "Temporal-native failure handling")

The core direction is **correct and worth adopting**: stop catch-and-return (which makes failed runs look COMPLETED to Temporal, hiding them from visibility/metrics and making `_finished` necessary), raise `ApplicationError` with structured details, and have the router branch on `describe()` for terminal states. The tests it proposes map to files that really exist (`tests/conftest.py`, `tests/test_runs_api.py`, `tests/test_workflow_integration.py`), and the rollout notes (worker restart, API contract change, frontend ordering) are accurate.

But the notes contain factual errors and one design weakness to correct before implementing:

1. **Wrong claim: "queries are rejected once the workflow ends."** Temporal *does* serve queries on closed workflows (a worker replays history), which is exactly why the **current** `_finished` hack works — today's frontend only ever learns "completed" by querying a finished workflow. The split is still the right architecture (post-terminal queries need a live worker + retained history, and behave badly for FAILED/TERMINATED runs), but the rationale in the notes is wrong, and implementers shouldn't be surprised that the old code worked.
2. **Wrong claim about the frontend: "mapPhase already has failed and cancelled."** `mapPhase` in `frontend/src/store/useGraphStore.ts` has **no `cancelled` case** (only the UI-side `RunPhase` union mentions it). With the notes' new enum values, `mapPhase` returns `undefined` for `cancelled`/`terminated`/`timed_out` unless the switch is extended — the notes' own suggested frontend patch is incomplete.
3. **Bug in the snippet:** `await default().payload_converter.from_payloads(...)` — `from_payloads` is synchronous; `await`ing it is a TypeError. Minor, but it's in the "copy me" code.
4. **Design weakness: history walk per status poll.** `_build_terminal_status` calls `fetch_history()` and scans events on *every* status request for a terminal run. The frontend stops polling on terminal phase, but any later page load / list view re-pays the cost, and after history retention expires the data is gone entirely.

### Revised plan (what I'd actually build)

Keep the notes' skeleton, with these changes:

- **Executor (keep, plus one addition):** replace catch-and-return with `ApplicationError("...", node_id, str(e), type="NodeExecutionFailed", non_retryable=True)`; delete `_finished`. *Addition:* give the user-input path the same treatment — when `_await_input` exhausts validation attempts (Task 1 issue 10), raise `ApplicationError(type="UserInputInvalid", details=[node_id])` rather than a raw `ValidationError`. One taxonomy, two types, both carrying the node id in `details[0]`.
- **Failure extraction (change):** instead of hand-walking history protobuf for `WorkflowExecutionFailedEventAttributes`, use the SDK surface: `try: await handle.result() except WorkflowFailureError as e:` and read `e.cause` (an `ApplicationError` proxy with `.type` and `.details`). Same information, ~10 lines instead of ~30, no proto/EventType imports, no payload-converter pitfalls (kills the notes' bug #3). Keep `fetch_history()` only for the completed-activities count — or skip that count entirely (see next point).
- **Terminal-status caching (add):** persist the terminal outcome into the existing `workflow_runs` table (columns: `status`, `failed_node`, `error_message`, `finished_at`) the **first** time the router observes a terminal `describe()`. Subsequent status requests hit the DB and never touch Temporal. This fixes the per-poll history walk, survives history retention, and gives the future "list runs for a graph" view real statuses for free. The router resolver becomes: DB-terminal? → serve from DB; else `describe()`; RUNNING → query; terminal → build once (via `handle.result()`), write back to DB, serve.
- **Frontend (keep, completed):** add `failed_node` + new enum values per the notes, **and** extend `mapPhase` with `cancelled` → `"cancelled"`, `terminated`/`timed_out` → `"failed"` (fixes notes error #2). The polling loop already stops on terminal phases.
- **Cancellation (keep):** unhandled `asyncio.CancelledError` → CANCELED is the desired semantic; just document it. Do **not** swallow it to fake COMPLETED — agreed with the notes. Note the interaction with Task 1 issue 7: the force-pause handler must distinguish *task* cancellation (its own doing) from *workflow* cancellation (let it propagate).
- **Sequencing:** (1) executor raise + `_finished` removal, (2) router split + DB write-back, (3) frontend enum/banner, (4) tests as the notes list them, plus one for `UserInputInvalid`.

---

## Task 3 — File-upload node design (MinIO locally → Cloudflare R2 in prod, config-only switch)

### Principles

- **Claim-check:** file bytes never enter Temporal payloads, node inputs/outputs, or the DB. Only a small `FileRef` flows between nodes; activities fetch/store bytes themselves against the object store.
- **Config-only portability:** all storage access goes through one S3-compatible adapter built from settings. MinIO and R2 both speak the S3 API, so switching = changing env vars, zero code.

### 1. Settings (`app/core/config.py`)

```
S3_ENDPOINT_URL   # MinIO: http://localhost:9000 | R2: https://<account_id>.r2.cloudflarestorage.com
S3_ACCESS_KEY / S3_SECRET_KEY
S3_BUCKET         # e.g. ai-pipeline-dev | ai-pipeline-prod
S3_REGION         # MinIO: us-east-1 (ignored) | R2: auto
S3_FORCE_PATH_STYLE=true   # safe for both; R2 also accepts path-style
```

### 2. Storage adapter (`app/storage/object_store.py`, new module)

Thin boto3 wrapper, no vendor branches anywhere:
- `client()` — `boto3.client("s3", endpoint_url=…, aws_access_key_id=…, …, config=Config(s3={"addressing_style": "path"}))`, built lazily from settings.
- `put_bytes(key, data, content_type) -> etag`, `get_bytes(key) -> bytes`, `delete(key)`,
- `presign_put(key, content_type, expires)` / `presign_get(key, expires)` — both MinIO and R2 support S3 presigned URLs, which is how large files bypass the API entirely.

**Sandbox trap (important):** `node_runner` is imported into the workflow sandbox via `with workflow.unsafe.imports_passed_through()`, and it imports the whole `nodes` package. A top-level `import boto3` in a node module would therefore be pulled through the workflow import chain. Keep the `boto3` import **inside** the adapter functions (or import the adapter lazily inside `execute()`), so the workflow sandbox never sees it. Activities are free to do I/O; workflows are not.

### 3. DB (`app/db/models.py` + `app/db/repositories/files.py`)

`files` table — metadata only, never bytes:
`id (uuid pk), user_id, graph_id?, workflow_id?, node_id?, bucket, key, filename, content_type, size_bytes, etag, created_at`.
Key layout: `user/{user_id}/{file_id}/{filename}` — collision-free, per-user listable, and the prefix works identically on MinIO and R2.

### 4. The claim-check token (`schemas/common_contracts.py`)

```python
class FileRef(BaseModel):
    file_id: str
    bucket: str
    key: str
    filename: str
    content_type: str
    size_bytes: int
```
One shared class, reused by every file port — required because `GraphBuilder.validate_with_errors` compares port schemas **by identity** (`is`), exactly like `TriggerOutput`/`IntListData` today.

### 5. Upload path (API, outside the workflow)

`POST /files` (multipart) → adapter `put_bytes` → insert `files` row → return `FileRef`.
For large files: `POST /files/presign` returns `{upload_url, file_id, key}`; the browser PUTs straight to MinIO/R2; `POST /files/{file_id}/confirm` finalizes the DB row (HEAD-check etag/size). Either way the API hands the frontend a `FileRef` and bytes never transit FastAPI→Temporal.

### 6. The nodes (registry + contract pattern, unchanged machinery)

- **`v1_file_trigger`** — `class v1FileTrigger(BaseUserNode, BaseTriggerNode)`:
  `input_ports={}`, `output_schema=FileRef`, `config_schema=FileRefConfig` (`{file_id: str}`).
  Rides the *existing* real-time input flow: node becomes ready → appears in `awaiting_input` → frontend shows an upload widget → uploads via `POST /files` → submits `{file_id}` through `POST /runs/{id}/input` → `execute()` (in the activity) looks up the `files` row, validates existence, emits the full `FileRef`. No new executor machinery at all.
- **`v1_file_processor`** (template for any transform) — `input_ports={"default": FileRef}`, `output_schema=FileRef`. Inside `execute()` (activity context): `get_bytes(ref.key)` → transform → `put_bytes(new_key, …)` → insert new `files` row → emit new `FileRef`. Never mutates the source object (immutable objects + new rows = replay/retry-safe: a retried activity overwrites the same deterministic key idempotently if `new_key` is derived from `file_id + node_id`).
- **`v1_file_sink`** — `input_ports={"default": FileRef}`, `output_slots=[]`; emits/logs a presigned GET URL so the user can download the result.

### 7. Temporal specifics

- Activities doing S3 I/O need a realistic `start_to_close_timeout` (the current global 30s is fine for small files; make it per-node-type when large files arrive) and benefit from `heartbeat` on long transfers (later).
- Idempotency on retry: derive object keys deterministically (`{file_id}/{node_id}/output`) so attempt 2 overwrites attempt 1 instead of orphaning objects; DB insert uses upsert-by-key.
- Payload size guard: `FileRef` is ~200 bytes — far under Temporal's 2MB payload cap, which is the whole point of the claim check.

### MinIO → R2 switch checklist (config only)

1. `S3_ENDPOINT_URL` → R2 account endpoint; 2. R2 API token's key/secret; 3. `S3_REGION=auto`; 4. bucket name. Code path identical. (Only caveat: R2 has no bucket-notification parity with MinIO events — nothing in this design uses them.)

---

## Assumptions & open questions

- **Output location:** the task said `text-file/review-report.md`, but the directory on disk is `text-files/` (plural) — wrote to `text-files/review-report.md`.
- Reviewed the **uncommitted working tree** (diff vs `4380506`) as "the new user-input implementation"; nothing was committed for it yet.
- Assumed the intended UX (from prior session discussion) that the awaiting node's **incoming payload** must be shown to the user — hence flagging the ids-only `awaiting_input` as a gap (Task 1, issue 8) rather than a style nit.
- Assumed re-prompt-on-invalid-input is desired (the `MAX_ATTEMPTS` loop implies it); the alternative — fail fast on first invalid input — would simplify `_await_input` considerably.
- Task 2: assumed 1s polling and the existing `workflow_runs` table may gain columns (no migration tooling found in repo — assumed manual/SQLAlchemy `create_all`).
- Task 3: assumed boto3 (not aioboto3) is acceptable in activities (Temporal activities run in a thread pool; sync I/O is fine at current scale), and that multi-user authz for `/files` follows the existing `MOCK_USER_ID` placeholder until real auth lands.
- Open question: should `v1_file_trigger` accept the upload *before* the run starts (config-time `file_id`, simpler) in addition to the real-time flow? Both fit the same contract.

