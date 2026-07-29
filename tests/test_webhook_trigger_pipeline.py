"""Webhook (ExternalInput) trigger behavior in multi-trigger graphs, driven ONLY
through the HTTP API.

A webhook trigger (`v1_webhook_trigger`, or a user node of base type "ExternalInput")
has no input ports and re-emits whatever JSON payload was seeded into its config via
`external_inputs` on `POST /runs/`. Its config defaults to `{}` (NodeDef.config), and
`WebhookPayload` requires a `payload` field, so a run that never seeds the node fails
deterministically the moment that node executes: `parse_config({})` raises a
`ValidationError`, node_runner wraps it non-retryable, and the run lands on `failed`
with `failed_node` pointing at the webhook node. This never happens at build/seed time
(seed_graph only pre-validates file/folder nodes) — it's purely a runtime failure.

Three graph shapes, each built fresh per test to avoid cross-test collisions:
  1. a plain trigger (v1_trigger_1) + a webhook trigger (v1_webhook_trigger)
  2. a file trigger (v1_file_trigger, real upload) + a webhook trigger
  3. two independent webhook triggers, one dev (v1_webhook_trigger) and one
     USER-DEFINED (base type "ExternalInput") — both must be seeded independently

Needs the full stack up (`make up`, sandbox image built). Skips if the app is
unreachable.
"""
from pathlib import Path

import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline

CSV_PATH = Path(__file__).parent / "test-files" / "tfile1.csv"


# sinks just echo the field(s) they receive, so the run's terminal result proves
# exactly what reached them.
SINK_TRIGGER_CODE = "def run(default, configs):\n    return {'number': default['number'], 'name': default['name']}\n"
SINK_WEBHOOK_CODE = "def run(default, configs):\n    return {'payload': default['payload']}\n"
# A FileRef-typed input port arrives as a pandas DataFrame of the file's own
# contents (collect_and_swap loads it via feather), not a dict of FileRef fields —
# same as any other file-consuming node, regardless of base type.
SINK_FILE_CODE = "def run(default, configs):\n    return {'columns': list(default.columns), 'row_count': int(len(default))}\n"


def _make_sink(c, stable: str, input_schema: str, code: str,
               binding_kinds: dict | None = None, contract: str | None = None) -> str:
    """A user 'sink' node with a single `default` input port of `input_schema`, under a
    STABLE name so it is created once and reused every run. Pass `contract` to reuse an
    already-registered sink contract of that shape."""
    if contract is None:
        contract = live.ensure(c, "/contracts/", {"name": f"shared_{stable}C",
                                                  "input_ports": {"default": input_schema},
                                                  "output_slots": {}, "config_schema": None})
    body = {"name": f"shared_{stable}", "type": "Sink", "contract": contract, "code_submission": code}
    if binding_kinds:
        body["binding_kinds"] = binding_kinds
    return live.ensure(c, "/nodes/", body)


# Reusable node *types* (contracts + nodes), stable-named so they're created once and
# reused across runs. A node type is just a template referenced by `type` in a graph —
# the same type backs several node ids across graphs, so identical sinks aren't
# re-registered per test.
@pytest.fixture(scope="module")
def norm_sink(c) -> str:
    return _make_sink(c, "NormSink", "TriggerOutput", SINK_TRIGGER_CODE)


@pytest.fixture(scope="module")
def wh_sink(c) -> str:
    return _make_sink(c, "WhSink", "WebhookPayload", SINK_WEBHOOK_CODE)


@pytest.fixture(scope="module")
def file_sink(c, fileref_sink_contract) -> str:
    return _make_sink(c, "FileSink", "FileRef", SINK_FILE_CODE,
                      binding_kinds={"store": "s3"}, contract=fileref_sink_contract)


@pytest.fixture(scope="module")
def user_webhook(c) -> str:
    """User-defined webhook: base type "Webhook", re-using the dev WebhookPayload schema
    for both its config and its single "default" output slot (BaseExternalInputNode.
    check_structure requires they be the same schema)."""
    contract_name = live.ensure(c, "/contracts/", {"name": "shared_UserWhC", "input_ports": {},
                                                   "output_slots": {"default": "WebhookPayload"},
                                                   "config_schema": "WebhookPayload"})
    return live.ensure(c, "/nodes/", {"name": "shared_user_webhook", "type": "Webhook",
                                      "contract": contract_name})  # requires_code=False


# ── 1. normal trigger + webhook trigger ───────────────────────────────────────

def _build_normal_and_webhook_graph(c, norm_sink, wh_sink) -> tuple[str, str]:
    graph = {
        "name": _u("normal_and_webhook"),
        "nodes": {
            "norm":      {"id": "norm",      "type": "v1_trigger_1"},
            "wh":        {"id": "wh",        "type": "v1_webhook_trigger"},
            "sink_norm": {"id": "sink_norm", "type": norm_sink},
            "sink_wh":   {"id": "sink_wh",   "type": wh_sink},
        },
        "edges": [
            {"from_node_id": "norm", "from_slot": "default", "to_node_id": "sink_norm", "to_port": "default"},
            {"from_node_id": "wh",   "from_slot": "default", "to_node_id": "sink_wh",   "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"], created["webhook_secret"]


def test_normal_and_webhook_triggers_fails_without_webhook_call(c, norm_sink, wh_sink):
    graph_id, _secret = _build_normal_and_webhook_graph(c, norm_sink, wh_sink)
    # No external_inputs -> the webhook node's config stays {} -> fails at runtime.
    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "wh", status


def test_normal_and_webhook_triggers_completes_when_called_via_webhook(c, norm_sink, wh_sink):
    graph_id, secret = _build_normal_and_webhook_graph(c, norm_sink, wh_sink)
    workflow_id = live.start_run(graph_id, external_inputs={"wh": {"payload": {"event": "ping"}}},
                                 webhook_secret=secret)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    assert result.get("sink_norm") == {"number": 10, "name": "nicola"}, status
    assert result.get("sink_wh") == {"payload": {"event": "ping"}}, status


# ── 2. file trigger + webhook trigger ─────────────────────────────────────────

def _build_file_and_webhook_graph(c, file_sink, wh_sink) -> tuple[str, str]:
    graph = {
        "name": _u("file_and_webhook"),
        "nodes": {
            "ft":        {"id": "ft",        "type": "v1_file_trigger"},
            "wh":        {"id": "wh",        "type": "v1_webhook_trigger"},
            "sink_file": {"id": "sink_file", "type": file_sink},
            "sink_wh":   {"id": "sink_wh",   "type": wh_sink},
        },
        "edges": [
            {"from_node_id": "ft", "from_slot": "default", "to_node_id": "sink_file", "to_port": "default"},
            {"from_node_id": "wh", "from_slot": "default", "to_node_id": "sink_wh",   "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"], created["webhook_secret"]


def test_file_and_webhook_triggers_fails_without_webhook_call(c, file_sink, wh_sink):
    graph_id, _secret = _build_file_and_webhook_graph(c, file_sink, wh_sink)
    live.upload_file(graph_id, "ft", CSV_PATH, "text/csv")  # file side satisfied
    workflow_id = live.start_run(graph_id)  # webhook side is not -> still fails
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "wh", status


def test_file_and_webhook_triggers_completes_when_both_satisfied(c, file_sink, wh_sink):
    graph_id, secret = _build_file_and_webhook_graph(c, file_sink, wh_sink)
    live.upload_file(graph_id, "ft", CSV_PATH, "text/csv")
    workflow_id = live.start_run(graph_id, external_inputs={"wh": {"payload": {"source": "test"}}},
                                 webhook_secret=secret)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    # tfile1.csv: columns name/number/"fun fact", 10 rows (number 6..15), unfiltered.
    assert result.get("sink_file") == {"columns": ["name", "number", "fun fact"], "row_count": 10}, status
    assert result.get("sink_wh") == {"payload": {"source": "test"}}, status


# ── 3. two different webhooks, one dev + one USER-DEFINED ────────────────────

def _build_two_webhooks_graph(c, user_webhook, wh_sink) -> tuple[str, str]:
    # Both sinks are the same WebhookPayload sink type at two distinct node ids —
    # each still receives only its own webhook's payload (keyed by node id).
    graph = {
        "name": _u("two_webhooks"),
        "nodes": {
            "wh1":   {"id": "wh1",   "type": "v1_webhook_trigger"},  # dev webhook
            "wh2":   {"id": "wh2",   "type": user_webhook},          # user-defined webhook
            "sink1": {"id": "sink1", "type": wh_sink},
            "sink2": {"id": "sink2", "type": wh_sink},
        },
        "edges": [
            {"from_node_id": "wh1", "from_slot": "default", "to_node_id": "sink1", "to_port": "default"},
            {"from_node_id": "wh2", "from_slot": "default", "to_node_id": "sink2", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"], created["webhook_secret"]


def test_two_webhooks_fails_when_request_only_calls_one(c, user_webhook, wh_sink):
    graph_id, secret = _build_two_webhooks_graph(c, user_webhook, wh_sink)
    # Only wh1's call arrives; wh2 (the user-defined webhook) is never seeded.
    workflow_id = live.start_run(graph_id, external_inputs={"wh1": {"payload": {"a": 1}}},
                                 webhook_secret=secret)
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "wh2", status


def test_two_webhooks_completes_when_request_calls_both(c, user_webhook, wh_sink):
    graph_id, secret = _build_two_webhooks_graph(c, user_webhook, wh_sink)
    workflow_id = live.start_run(graph_id, external_inputs={
        "wh1": {"payload": {"a": 1}},
        "wh2": {"payload": {"b": 2}},
    }, webhook_secret=secret)
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    # Each sink got its own webhook's payload, no cross-contamination between the two.
    assert result.get("sink1") == {"payload": {"a": 1}}, status
    assert result.get("sink2") == {"payload": {"b": 2}}, status
