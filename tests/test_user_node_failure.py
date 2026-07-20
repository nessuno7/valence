"""User-node runtime failure paths, driven ONLY through the HTTP API.

When a user node's sandbox code misbehaves, the run must reach a `failed` terminal
phase with `failed_node` pointing at the offending node — never hang or complete. Two
shapes fail *deterministically* on the first attempt (node_runner wraps them
non-retryable): the body RAISES (sandbox returns status="error" -> ApplicationError),
and the body returns a WRONG-TYPED output (emit's pydantic validation -> ValidationError,
caught in node_runner). A third shape — an UNKNOWN output slot — is a KeyError inside
emit that is NOT wrapped non-retryable, so it burns the RetryPolicy (MAX_ATTEMPTS=3) and
then fails; it still lands on `failed`, just after retries. All three are surfaced as
`failed_node` == the graph node id by base_executor's ActivityError wrapper.

Pipeline (all IntBox {value:int}): trg (Trigger) -> p (Processor, the failing body) -> s (sink).
`p` fails, so `s` never runs.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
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


TRIGGER_CODE = "def run(configs):\n    return {'default': {'value': 3}}\n"
SINK_CODE = "def run(default, configs):\n    return {'result': default['value']}\n"

# ── the three failing processor bodies ────────────────────────────────────────
RAISE_CODE = "def run(default, configs):\n    raise ValueError('boom from user code')\n"
# IntBox.value is an int; a str fails emit()'s model_validate -> deterministic ValidationError.
WRONG_TYPE_CODE = "def run(default, configs):\n    return {'default': {'value': 'not an int'}}\n"
# 'nope' isn't a declared output slot -> emit() hits contract.output_slots['nope'] -> KeyError.
UNKNOWN_SLOT_CODE = "def run(default, configs):\n    return {'nope': {'value': 1}}\n"


def _failing_graph(c, proc_code: str) -> str:
    """Build trigger -> processor(proc_code) -> sink and return the graph id. The
    processor's graph node id is always 'p'."""
    trg_c, proc_c, sink_c = _u("FailTrgC"), _u("FailProcC"), _u("FailSinkC")
    assert _post(c, "/contracts/", {"name": trg_c, "input_ports": {},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": proc_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {"default": "IntBox"}, "config_schema": None})["valid"]
    assert _post(c, "/contracts/", {"name": sink_c, "input_ports": {"default": "IntBox"},
                                    "output_slots": {}, "config_schema": None})["valid"]

    trg_n, proc_n, sink_n = _u("fail_trigger"), _u("fail_proc"), _u("fail_sink")
    assert _post(c, "/nodes/", {"name": trg_n,  "type": "Trigger",   "contract": trg_c,  "code_submission": TRIGGER_CODE})["valid"]
    assert _post(c, "/nodes/", {"name": proc_n, "type": "Processor", "contract": proc_c, "code_submission": proc_code})["valid"]
    assert _post(c, "/nodes/", {"name": sink_n, "type": "sink",      "contract": sink_c, "code_submission": SINK_CODE})["valid"]

    graph = {
        "name": _u("fail_pipeline"),
        "nodes": {
            "trg": {"id": "trg", "type": trg_n},
            "p":   {"id": "p",   "type": proc_n},
            "s":   {"id": "s",   "type": sink_n},
        },
        "edges": [
            {"from_node_id": "trg", "from_slot": "default", "to_node_id": "p", "to_port": "default"},
            {"from_node_id": "p",   "from_slot": "default", "to_node_id": "s", "to_port": "default"},
        ],
    }
    created = _post(c, "/graphs/", graph)
    assert created["valid"] is True, created["validation_errors"]
    return created["id"]


def _run_and_expect_failed_at_p(c, proc_code: str):
    workflow_id = live.start_run(_failing_graph(c, proc_code))
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert status["failed_node"] == "p", status
    return status


def test_body_that_raises_fails_the_node(c):
    _run_and_expect_failed_at_p(c, RAISE_CODE)


def test_wrong_typed_output_fails_the_node(c):
    _run_and_expect_failed_at_p(c, WRONG_TYPE_CODE)


def test_unknown_output_slot_fails_the_node(c):
    # Fails after retries (KeyError isn't wrapped non-retryable) but still terminates.
    _run_and_expect_failed_at_p(c, UNKNOWN_SLOT_CODE)
