from ..core.processor import BaseProcessorNode 
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_llm_cntr
from ....core.contract import NodeContract
from ....core.binding import DEFAULT_LANGFUSE_REF
from ....dev.file_schema import FileRef
from pydantic import BaseModel

@register_type("Llm")
class BaseLlmNode(BaseProcessorNode):
    category = "llm"
    color = "#f5de10"
    binding_kinds = {"llm": "llm"}
    requires_code = False              # execute is fixed (config-driven); no user snippet
    code_instructions = ""             # no editor for this family → no guidance to show

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # LLM: config schema must expose a 'model' field, and an llm binding must be present.
        errors = []
        cs = contract.config_schema
        if cs is None or "model" not in cs.model_fields or "prompt"not in cs.model_fields:
            errors.append("LLM node config must define a 'model' and 'prompt' fields selecting the model from openrouter avaiable models")

        if not any(kind == DEFAULT_LANGFUSE_REF.kind for kind in binding_kinds.values()):
            errors.append(f"LLM node must declare a '{DEFAULT_LANGFUSE_REF.kind}' binding to reach a provider")

        return errors
    
    def collect_files(self, v, files: list):
        """JSON-safe copy with each FileRef replaced by its filename (so the model sees
        which file is which), collecting the refs for separate byte download."""
        if isinstance(v, FileRef):
            files.append(v)
            return v.filename                     # ← seeded with the file name
        if isinstance(v, BaseModel):
            return {k: self.collect_files(x, files) for k, x in v}
        if isinstance(v, list):
            return [self.collect_files(x, files) for x in v]
        if isinstance(v, dict):
            return {k: self.collect_files(x, files) for k, x in v.items()}
        return v

    async def execute(self, inputs: dict, configs: dict, code_submission:str = None):
        # code_output = self.user_node_helper(inputs, configs, code_submission)
        from pydantic_ai import BinaryContent
        import asyncio
        import json

        parsed_configs = self.parse_config(configs)
        agent_name = parsed_configs.model
        prompt = parsed_configs.prompt

        parsed_inputs = self.parse_inputs(inputs)

        agent = self.get_resources("llm", model_id= agent_name, output_type=self.contract.output_slots, prompt= prompt)
        store = self.get_resources("store")

        files = []
        dicts = {port: self.collect_files(m, files) for port, m in parsed_inputs.items()}
        content = [json.dumps(dicts)]
        for ref in files:
            content.append(f"{ref.filename}:")
            raw = await asyncio.to_thread(store.download, ref.key)   # blocking boto3 off the event loop
            content.append(BinaryContent(data=raw, media_type=ref.content_type))

        # save all the files modified by code to 

        from temporalio.exceptions import ApplicationError
        from pydantic_ai.exceptions import ModelHTTPError

        try:
            result = await agent.run(content)
        except ModelHTTPError as e:
            # 400/404 == bad/unknown model id (OpenRouter uses 400 for an invalid
            # model ID): deterministic, don't retry.
            # 401/403 == auth misconfig: also permanent, but not a "bad model".
            # 429 (rate limit) and 5xx are transient → let Temporal retry.
            if e.status_code in (400, 404):
                raise ApplicationError(
                    "llm agent not recognized or not supported",
                    non_retryable=True,
                ) from e
            if e.status_code in (401, 403):
                raise ApplicationError(
                    "llm provider auth failed",
                    non_retryable=True,
                ) from e
            raise
        
        out = {}
        for slot in self.contract.output_slots:
            out |= self.emit(slot, getattr(result.output, slot))
        return out
    

@register_node("v1_llm_proc_1")
class v1LlmProcessor1(BaseLlmNode):
    contract = v1_llm_cntr
    label = "Processor: str -> str"
    description = "Fixes grammar mistakes"
    # Inherits BaseLlmNode.execute: prompt comes from config, inputs (dicts + files)
    # are flattened into the user prompt, every output slot is emitted.

    async def execute(self, inputs, configs):
        parsed_configs = self.parse_config(configs)      # LllmModelConfig(model, prompt)
        model_id = parsed_configs.model
        prompt = parsed_configs.prompt                   # system prompt now lives in config

        parsed_inputs = self.parse_inputs(inputs)        # single "input" port (SingleString)
        sentence = parsed_inputs["input"].sentence

        # Resolver collapses the output_slots dict into one model; read the single
        # "default" slot back off result.output.
        agent = self.get_resources("llm", model_id=model_id,
                                   output_type=self.contract.output_slots, prompt=prompt)

        from temporalio.exceptions import ApplicationError
        from pydantic_ai.exceptions import ModelHTTPError

        try:
            result = await agent.run(sentence)
        except ModelHTTPError as e:
            # 400/404 == bad/unknown model id (OpenRouter uses 400 for an invalid
            # model ID): deterministic, don't retry.
            # 401/403 == auth misconfig: also permanent, but not a "bad model".
            # 429 (rate limit) and 5xx are transient → let Temporal retry.
            if e.status_code in (400, 404):
                raise ApplicationError(
                    "llm agent not recognized or not supported",
                    non_retryable=True,
                ) from e
            if e.status_code in (401, 403):
                raise ApplicationError(
                    "llm provider auth failed",
                    non_retryable=True,
                ) from e
            raise

        return self.emit("default", result.output.default.model_dump())
