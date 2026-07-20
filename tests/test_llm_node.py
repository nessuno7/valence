"""LLM processor node — default binding + bad-model failure.

Two levels of coverage:

* In-process node tests (always run): drive `v1_llm_proc_1.execute` directly with
  the `llm` resolver swapped for a fake agent — no network. One asserts the
  platform-DEFAULT binding flows through and the output is contract-shaped and
  feeds the sentence sink; the other makes the fake agent raise a 4xx
  `ModelHTTPError` and asserts the node re-raises a non-retryable `ApplicationError`
  carrying the "not recognized or not supported" message.

* A full-graph test (skipped when the stack is offline): builds the 3-node LLM
  pipeline and runs it through Temporal with a bogus model id, asserting the
  workflow FAILS with that same message — the real end-to-end path.
"""
import asyncio

import pytest

from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.bindings import registry as binding_registry
from app.workflow_engine.core.binding import default_binding_pool, DEFAULT_LANGFUSE_ID
import app.workflow_engine.bindings  # noqa: F401  — ensure the "llm" resolver is registered
from tests import live

USER = "user_dev_001"


class _FakeResult:
    def __init__(self, output):
        self.output = output


def _install_fake_llm(monkeypatch, run_impl):
    """Swap the registered 'llm' resolver for one returning a fake agent whose async
    `.run()` delegates to `run_impl(out_model, sentence)`. `out_model` is the combined
    output model the real resolver builds from the contract's output_slots dict (one
    field per slot); the node reads result.output.<slot> back off it. Captures the
    ResourceRef and kwargs it was called with so a test can assert the default binding
    + config actually flowed to the resolver."""
    captured = {}

    def fake_resolve(ref, user_id, **kwargs):
        captured["ref"] = ref
        captured["user_id"] = user_id
        captured["kwargs"] = kwargs

        from pydantic import create_model
        slots = kwargs["output_type"]
        out_model = create_model("LlmOutput", **{s: (schema, ...) for s, schema in slots.items()})

        class _FakeAgent:
            async def run(self, sentence):
                return _FakeResult(run_impl(out_model, sentence))

        return _FakeAgent()

    monkeypatch.setitem(binding_registry._resolvers, "llm", fake_resolve)
    return captured


def test_llm_processor_runs_on_default_binding(monkeypatch):
    # Fake agent returns a valid, contract-shaped structured output.
    captured = _install_fake_llm(
        monkeypatch,
        lambda out_model, sentence: out_model(default={"sentence": f"fixed: {sentence}", "name": "bot"}),
    )

    llm = resolve("v1_llm_proc_1")()
    llm._user_id = USER
    llm._bindings = default_binding_pool({})   # injects DEFAULT_LANGFUSE_REF under alias "llm"

    out = asyncio.run(llm.execute(
        inputs={"input": {"sentence": "helo wrld"}},
        configs={"model": "meta-llama/llama-3.1-8b-instruct", "prompt": "Fix grammar"},
    ))

    # The platform-default llm binding is what reached the resolver, with the config.
    assert captured["ref"].kind == "llm"
    assert captured["ref"].id == DEFAULT_LANGFUSE_ID
    assert captured["kwargs"]["model_id"] == "meta-llama/llama-3.1-8b-instruct"
    assert captured["kwargs"]["prompt"] == "Fix grammar"

    # Processor output is the agent's structured output, validated to the contract.
    assert out == {"default": {"sentence": "fixed: helo wrld", "name": "bot"}}

    # And it feeds the sentence sink cleanly (the third pipeline node).
    sink = resolve("v1_sentence_sink")()
    sink_out = asyncio.run(sink.execute(inputs={"default": out["default"]}))
    assert sink_out == {"sentence": "fixed: helo wrld", "name": "bot"}


def test_llm_bad_model_raises_application_error(monkeypatch):
    from temporalio.exceptions import ApplicationError
    from pydantic_ai.exceptions import ModelHTTPError

    def _raise_404(out_model, sentence):
        raise ModelHTTPError(status_code=404, model_name="totally/made-up")

    _install_fake_llm(monkeypatch, _raise_404)

    llm = resolve("v1_llm_proc_1")()
    llm._user_id = USER
    llm._bindings = default_binding_pool({})

    with pytest.raises(ApplicationError) as excinfo:
        asyncio.run(llm.execute(
            inputs={"input": {"sentence": "hi"}},
            configs={"model": "totally/made-up", "prompt": "Fix grammar"},
        ))
    assert "llm agent not recognized or not supported" in str(excinfo.value)
    assert excinfo.value.non_retryable is True


# ── Full-graph run through the live stack (skipped when offline) ─────────────────

@live.skip_if_offline
def test_llm_pipeline_bad_model_fails_workflow():
    # Bogus model id → the llm activity raises a non-retryable ApplicationError, so
    # the run reaches the "failed" phase with that message surfaced on /status.
    # Endpoint-driven (create graph → start run → poll), not GraphExecutor directly.
    from tests.helpers import build_v1_llm_pipeline

    graph_id = live.create_graph_from(
        build_v1_llm_pipeline(model_id="totally/does-not-exist-xyz"), "v1_llm_badmodel"
    )
    workflow_id = live.start_run(graph_id)
    status = live.poll_for_phase(workflow_id, "failed", timeout=live.LOOP_POLL_TIMEOUT)
    assert "not recognized or not supported" in status["message"], status
