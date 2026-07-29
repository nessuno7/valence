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

Pipeline: trg (Trigger, emits a bool list — the only per-test node) -> dec (shared
count_decision UserInput, config {decision: bool}) -> s (shared count_sink). `dec`
parks awaiting its config; the test feeds it over /input.

Needs the full stack up (`make up`, sandbox image built). Skips if the app is unreachable.
"""


from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


# trigger: no input/config → emit a fixed bool list for the decision node to tally.
TRIGGER_CODE = "def run(configs):\n    return {'default': {'numeri': [True, True, False]}}\n"


def _build_input_graph(c, bool_list_schema, count_decision, count_sink) -> str:
    """Build trg (Trigger) -> dec (UserInput, config {decision: bool}) -> s (sink) and
    return the graph id. `dec` carries NO build-time config, so it parks awaiting input.
    Only the trigger is registered here — its contract ({} -> shared bool-list schema)
    has no catalog equivalent; dec/s are the shared catalog nodes."""
    trg_c = live.ensure(c, "/contracts/", {"name": "shared_BoolListTrigC", "input_ports": {},
                                           "output_slots": {"default": bool_list_schema},
                                           "config_schema": None})
    trg_n = live.ensure(c, "/nodes/", {"name": "shared_bool_list_trigger", "type": "Trigger",
                                       "contract": trg_c, "code_submission": TRIGGER_CODE})

    graph = {
        "name": _u("cfg_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": trg_n},
            "dec": {"id": "dec", "type": count_decision},   # no config → parks awaiting input
            "s":   {"id": "s",   "type": count_sink},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "dec", "to_port": "default"},
            {"from_node_id": "dec", "from_slot": "default", "to_node_id": "s",   "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"]


def test_invalid_config_is_rejected_then_valid_completes(c, bool_list_schema, count_decision, count_sink):
    # dec parks awaiting; feed it a type-invalid config ("nope" isn't a bool) — it must be
    # REFUSED and the node keeps awaiting with `incoming` showing the rejected value — then
    # a valid config lets the run finish. numeri=[T,T,F], decision=True → 2 Trues.
    workflow_id = live.start_run(_build_input_graph(c, bool_list_schema, count_decision, count_sink))
    live.poll_for_awaiting(workflow_id, "dec", timeout=live.LOOP_POLL_TIMEOUT)

    bad = {"decision": "nope"}
    assert live.provide_input(workflow_id, "dec", bad).status_code == 200
    # still awaiting, and the refused value is surfaced back (not consumed as valid).
    live.poll_for_awaiting_value(workflow_id, "dec", bad, timeout=live.LOOP_POLL_TIMEOUT)

    assert live.provide_input(workflow_id, "dec", {"decision": True}).status_code == 200
    status = live.poll_for_phase(workflow_id, "completed", timeout=live.LOOP_POLL_TIMEOUT)
    result = status.get("result") or {}
    assert result.get("s", {}).get("count") == 2, status


def test_invalid_config_max_attempts_fails_the_run(c, bool_list_schema, count_decision, count_sink):
    # Three DISTINCT invalid submissions in a row exhaust the retry budget (MAX_ATTEMPTS=3):
    # the run fails with a non-retryable UserInputInvalid, pinned to node 'dec'. Poll the
    # surfaced `incoming` between sends so each is consumed & rejected before the next.
    workflow_id = live.start_run(_build_input_graph(c, bool_list_schema, count_decision, count_sink))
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
