"""Unit tests for BaseNode._run_dev — the dev (un-sandboxed) escape hatch.

Spec: the snippet's run() has the SAME signature AND the SAME argument types as
the sandbox one — one named param per input port plus `configs` (and `run_count`
only for loops), each a plain dict (model_dump'd) exactly as the sandbox delivers
it. `self` is in run()'s globals, and run() returns the same raw output dict as
the sandbox (the family's execute emits it). _run_dev returns {status, result,
error}. The point: one code_submission runs identically dev and non-dev.

No server, no docker: these call _run_dev directly on a registered dev node.
"""
import asyncio

import app.workflow_engine.dev.nodes  # noqa: F401 — registers dev nodes/contracts
from app.workflow_engine.dev.nodes.core.processor import v1IntDouble


def _node() -> v1IntDouble:
    n = v1IntDouble()
    n.dev = True
    return n


def _run(snippet: str, inputs=None, configs=None, run_count=None) -> dict:
    return asyncio.run(_node()._run_dev(inputs, configs, snippet, run_count=run_count))


INPUTS = {"default": {"value": 3}}

# The exact sandbox contract: ports are plain dicts, accessed by key — this is
# byte-for-byte the snippet form used by the docker-sandbox pipeline tests
# (see tests/test_user_node_pipeline.py). Running it under dev proves parity.
DOUBLE_CODE = "def run(default, configs):\n    return {'default': {'value': default['value'] * 2}}\n"


def test_ports_arrive_as_plain_dicts_like_the_sandbox():
    # Key access (not attribute access) proves the port arrives as a dict, the
    # same type the sandbox runner passes — so sandbox code runs unchanged here.
    out = _run(DOUBLE_CODE, INPUTS)
    assert out == {"status": "ok", "result": {"default": {"value": 6}}, "error": None}


def test_self_is_in_scope():
    out = _run("def run(default, configs):\n    return {'slots': self.get_output_slots()}", INPUTS)
    assert out["status"] == "ok", out["error"]
    assert out["result"] == {"slots": ["default"]}


def test_configs_defaults_to_empty_dict():
    out = _run("def run(default, configs):\n    return {'cfg': configs}", INPUTS, configs=None)
    assert out["status"] == "ok", out["error"]
    assert out["result"] == {"cfg": {}}


def test_run_count_forwarded_only_when_given():
    # Sandbox symmetry: a non-loop run(default, configs) must not get an
    # unexpected run_count kwarg; a loop run receives it by name.
    out = _run("def run(default, configs):\n    return {'ok': True}", INPUTS, run_count=None)
    assert out["status"] == "ok", out["error"]

    out = _run("def run(default, configs, run_count):\n    return {'rc': run_count}", INPUTS, run_count=2)
    assert out["status"] == "ok", out["error"]
    assert out["result"] == {"rc": 2}


def test_async_run_is_awaited():
    out = _run("async def run(default, configs):\n    return {'default': {'value': default['value']}}", INPUTS)
    assert out["status"] == "ok", out["error"]
    assert out["result"] == {"default": {"value": 3}}


def test_snippet_error_returns_error_shape():
    out = _run("def run(default, configs):\n    raise ValueError('boom')", INPUTS)
    assert out["status"] == "error"
    assert out["result"] is None
    assert "boom" in out["error"]
