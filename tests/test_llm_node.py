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
import os
import uuid

import pytest

from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.bindings import registry as binding_registry
from app.workflow_engine.core.binding import default_binding_pool, DEFAULT_LANGFUSE_ID
import app.workflow_engine.bindings  # noqa: F401  — ensure the "llm" resolver is registered

USER = "user_dev_001"


class _FakeResult:
    def __init__(self, output):
        self.output = output


def _install_fake_llm(monkeypatch, run_impl):
    """Swap the registered 'llm' resolver for one returning a fake agent whose async
    `.run()` delegates to `run_impl(output_type, sentence)`. Captures the ResourceRef
    and kwargs it was called with so a test can assert the default binding + config
    actually flowed to the resolver."""
    captured = {}

    def fake_resolve(ref, user_id, **kwargs):
        captured["ref"] = ref
        captured["user_id"] = user_id
        captured["kwargs"] = kwargs

        class _FakeAgent:
            async def run(self, sentence):
                return _FakeResult(run_impl(kwargs["output_type"], sentence))

        return _FakeAgent()

    monkeypatch.setitem(binding_registry._resolvers, "llm", fake_resolve)
    return captured


def test_llm_processor_runs_on_default_binding(monkeypatch):
    # Fake agent returns a valid, contract-shaped structured output.
    captured = _install_fake_llm(
        monkeypatch,
        lambda output_type, sentence: output_type(sentence=f"fixed: {sentence}", name="bot"),
    )

    llm = resolve("v1_llm_proc_1")()
    llm._user_id = USER
    llm._bindings = default_binding_pool({})   # injects DEFAULT_LANGFUSE_REF under alias "llm"

    out = asyncio.run(llm.execute(
        inputs={"input": {"sentence": "helo wrld"}, "prompt": {"sentence": "Fix grammar"}},
        configs={"sentence": "meta-llama/llama-3.1-8b-instruct"},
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

    def _raise_404(output_type, sentence):
        raise ModelHTTPError(status_code=404, model_name="totally/made-up")

    _install_fake_llm(monkeypatch, _raise_404)

    llm = resolve("v1_llm_proc_1")()
    llm._user_id = USER
    llm._bindings = default_binding_pool({})

    with pytest.raises(ApplicationError) as excinfo:
        asyncio.run(llm.execute(
            inputs={"input": {"sentence": "hi"}, "prompt": {"sentence": "Fix grammar"}},
            configs={"sentence": "totally/made-up"},
        ))
    assert "llm agent not recognized or not supported" in str(excinfo.value)
    assert excinfo.value.non_retryable is True


# ── Full-graph run through Temporal (skipped when the stack is offline) ──────────

def _temporal_reachable() -> bool:
    import httpx
    try:
        httpx.get("http://localhost:8000/health", timeout=2).raise_for_status()
        return True
    except Exception:
        return False


def _cause_chain_text(exc) -> str:
    """Flatten a Temporal failure's cause chain to one string. The node's
    ApplicationError message lives a few `.cause` hops down (WorkflowFailureError →
    ActivityError → ApplicationError)."""
    parts, seen = [], set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        parts.append(str(exc))
        exc = getattr(exc, "cause", None) or exc.__cause__
    return " | ".join(parts)


@pytest.mark.skipif(not _temporal_reachable(), reason="Stack not reachable — start Temporal + worker")
def test_llm_pipeline_bad_model_fails_workflow():
    from temporalio.client import Client, WorkflowFailureError
    from temporalio.contrib.pydantic import pydantic_data_converter
    from app.workflow_engine.engine.graph_executor import GraphExecutor
    from app.workflow_engine.engine.input_class.executor_input import BaseExecutorInput
    from app.api.deps import MOCK_USER_ID
    from tests.helpers import build_v1_llm_pipeline

    async def _run():
        client = await Client.connect(
            f"{os.getenv('TEMPORAL_HOST', 'localhost')}:{os.getenv('TEMPORAL_PORT', '7233')}",
            data_converter=pydantic_data_converter,
        )
        graph = build_v1_llm_pipeline(model_id="totally/does-not-exist-xyz")
        return await client.execute_workflow(
            GraphExecutor.run,
            BaseExecutorInput(graph_def=graph, user_id=MOCK_USER_ID, subgraph_dict={}),
            id=f"v1-llm-badmodel-{uuid.uuid4()}",
            task_queue="graph-executor",
        )

    with pytest.raises(WorkflowFailureError) as excinfo:
        asyncio.run(_run())
    assert "llm agent not recognized or not supported" in _cause_chain_text(excinfo.value)
