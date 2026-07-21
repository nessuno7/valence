"""User-node config-schema validation at run time, driven ONLY through the HTTP API.

`test_user_node_pipeline` already covers the *happy* config path (a user Processor/Gate
and a UserInput decision node all run with VALID config). This file covers the seam the
memory note flagged as untested: a user node's `config_schema` REJECTING bad config.

The only place a user node's config_schema is actually enforced is the UserInput retry
loop (`graph_executor._await_input`). Build-time config on a plain user node is NOT
schema-checked (`validate_config_at_build` is False for user nodes — see
base_builder), and node_runner passes that config straight to the sandbox, so a missing
field there surfaces as an incidental KeyError inside user code, not a deterministic
ValidationError. So the deterministic-validation contract lives entirely on the input
node, and that's what these two tests pin:

  - invalid submission is rejected, the node KEEPS awaiting (its `incoming` shows the
    refused value), and a subsequent VALID submission lets the run complete — the
    reject-then-accept loop.
  - MAX_ATTEMPTS (=3) distinct invalid submissions in a row → the run fails with a
    non-retryable UserInputInvalid error, `failed_node` == the input node id.

Pipeline: trg (Trigger, emits a bool list) -> dec (UserInput, config {decision: bool})
-> s (sink). `dec` parks awaiting its config; the test feeds it over /input.

Needs the full stack up (`make up`, sandbox image built). Skips if the app is unreachable.
"""
import uuid

import httpx
import pytest

from tests import live

pytestmark = live.skip_if_offline


@pytest.fixture(scope="module")
def c():
    client = httpx.Client(base_url=live.BASE_URL, timeout=30.0, follow_redirects=True)
    yield client
    client.close()


def _u(prefix: str) -> str:
    return f"test_{prefix}_{uuid.uuid4().hex[:8]}"


def _post(c, path: str, body: dict) -> dict:
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


# trigger: no input/config → emit a fixed bool list for the decision node to tally.
TRIGGER_CODE = "def run(configs):\n    return {'default': {'numeri': [True, True, False]}}\n"
# decision (UserInput): count entries equal to the runtime-supplied `decision` flag.
DECISION_CODE = (
    "def run(default, configs):\n"
    "    decision = configs['decision']\n"
    "    return {'default': {'value': sum(1 for b in default['numeri'] if b == decision)}}\n"
)
# sink: terminal — surface the count.
SINK_CODE = "def run(default, configs):\n    return {'count': default['value']}\n"


def _build_input_graph(c) -> str:
    """Build trg (Trigger) -> dec (UserInput, config {decision: bool}) -> s (sink) and
    return the graph id. `dec` carries NO build-time config, so it parks awaiting input."""
    boollist, truefalse = _u("boollist"), _u("truefalse")
    assert _post(c, "/schemas/", {"name": boollist,
                                  "fields": {"numeri": {"container": "list", "arg": "bool"}}})["valid"]
    assert _post(c, "/schemas/", {"name": truefalse, "fields": {"decision": "bool"}})["valid"]

    trg_c, dec_c, sink_c = _u("CfgTrgC"), _u("CfgDecC"), _u("CfgSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": boollist}, "config_schema": None})["valid"]
    # decision: boollist in -> IntBox out, runtime config = truefalse ({decision: bool}).
    assert _post(c, "/contracts/", {"name": dec_c, "input_ports": {"default": boollist},
                                    "output_slots": {"default": "IntBox"}, "config_schema": truefalse})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, dec_n, sink_n = _u("cfg_trigger"), _u("cfg_decision"), _u("cfg_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": dec_n,  "type": "UserInput", "contract": dec_c,  "code_submission": DECISION_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": SINK_CODE})["valid"]

    graph = {
        "name": _u("cfg_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": trg_n},
            "dec": {"id": "dec", "type": dec_n},   # no config → parks awaiting input
            "s":   {"id": "s",   "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "dec", "to_port": "default"},
            {"from_node_id": "dec", "from_slot": "default", "to_node_id": "s",   "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"]


def test_invalid_config_is_rejected_then_valid_completes(c):
    # dec parks awaiting; feed it a type-invalid config ("nope" isn't a bool) — it must be
    # REFUSED and the node keeps awaiting with `incoming` showing the rejected value — then
    # a valid config lets the run finish. numeri=[T,T,F], decision=True → 2 Trues.
    workflow_id = live.start_run(_build_input_graph(c))
    live.poll_for_awaiting(workflow_id, "dec", timeout=live.LOOP_POLL_TIMEOUT)

    bad = {"decision": "nope"}
    assert live.provide_input(workflow_id, "dec", bad).status_code == 200
    # still awaiting, and the refused value is surfaced back (not consumed as valid).
    live.poll_for_awaiting_value(workflow_id, "dec", bad, timeout=live.LOOP_POLL_TIMEOUT)

    assert live.provide_input(workflow_id, "dec", {"decision": True}).status_code == 200
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    assert result.get("s", {}).get("count") == 2, status


def test_invalid_config_max_attempts_fails_the_run(c):
    # Three DISTINCT invalid submissions in a row exhaust the retry budget (MAX_ATTEMPTS=3):
    # the run fails with a non-retryable UserInputInvalid, pinned to node 'dec'. Poll the
    # surfaced `incoming` between sends so each is consumed & rejected before the next.
    workflow_id = live.start_run(_build_input_graph(c))
    live.poll_for_awaiting(workflow_id, "dec", timeout=live.LOOP_POLL_TIMEOUT)

    invalids = [{"decision": "nope"}, {"decision": 7}, {"decision": [1]}]  # none coerce to bool
    for bad in invalids[:-1]:
        assert live.provide_input(workflow_id, "dec", bad).status_code == 200
        live.poll_for_awaiting_value(workflow_id, "dec", bad, timeout=live.LOOP_POLL_TIMEOUT)
    # the 3rd rejection hits the attempt ceiling and raises instead of re-asking.
    assert live.provide_input(workflow_id, "dec", invalids[-1]).status_code == 200

    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "dec", status
    assert "UserInputInvalid" in (status.get("message") or ""), status
