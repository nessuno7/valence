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

Pipeline (all IntBox {value:int}): trg (shared intbox_trigger) -> p (Processor, the
failing body — the only per-test node) -> s (shared count_sink). `p` fails, so `s`
never runs.

Needs the full stack up (`make up`, sandbox image built): app + worker + temporal +
minio. Skips if the app is unreachable.
"""


import pytest

from tests import live
from tests.live import uid as _u, post as _post

pytestmark = live.skip_if_offline


# ── the three failing processor bodies ────────────────────────────────────────
RAISE_CODE = "def run(default, configs):\n    raise ValueError('boom from user code')\n"
# IntBox.value is an int; a str fails emit()'s model_validate -> deterministic ValidationError.
WRONG_TYPE_CODE = "def run(default, configs):\n    return {'default': {'value': 'not an int'}}\n"
# 'nope' isn't a declared output slot -> emit() hits contract.output_slots['nope'] -> KeyError.
UNKNOWN_SLOT_CODE = "def run(default, configs):\n    return {'nope': {'value': 1}}\n"


@pytest.fixture
def run_and_expect_failed_at_p(c, intbox_trigger, intbox_proc_contract, count_sink):
    """Build trigger -> processor(proc_code) -> sink, run it, and assert the run fails
    at 'p'. Trigger/sink and the processor's contract come from the shared catalog —
    only the failing body itself is registered per test."""
    def _run(proc_code: str) -> dict:
        proc_n = _u("fail_proc")
        assert _post(c, "/nodes/", {"name": proc_n, "type": "Processor",
                                    "contract": intbox_proc_contract,
                                    "code_submission": proc_code})["valid"]
        graph = {
            "name": _u("fail_pipeline"),
            "nodes": {
                "trg": {"id": "trg", "type": intbox_trigger},
                "p":   {"id": "p",   "type": proc_n},
                "s":   {"id": "s",   "type": count_sink},
            },
            "edges": [
                {"from_node_id": "trg", "from_slot": "default", "to_node_id": "p", "to_port": "default"},
                {"from_node_id": "p",   "from_slot": "default", "to_node_id": "s", "to_port": "default"},
            ],
        }
        created = _post(c, "/graphs/", graph)
        assert created["valid"] is True, created["validation_errors"]

        workflow_id = live.start_run(created["id"])
        status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
        assert status["failed_node"] == "p", status
        return status
    return _run


def test_body_that_raises_fails_the_node(run_and_expect_failed_at_p):
    run_and_expect_failed_at_p(RAISE_CODE)


def test_wrong_typed_output_fails_the_node(run_and_expect_failed_at_p):
    run_and_expect_failed_at_p(WRONG_TYPE_CODE)


def test_unknown_output_slot_fails_the_node(run_and_expect_failed_at_p):
    # Fails after retries (KeyError isn't wrapped non-retryable) but still terminates.
    run_and_expect_failed_at_p(UNKNOWN_SLOT_CODE)
