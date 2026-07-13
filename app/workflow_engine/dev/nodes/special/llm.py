from ..core.processor import BaseProcessorNode 
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_llm_cntr
from ....core.contract import NodeContract
from ....core.binding import DEFAULT_LANGFUSE_REF

@register_type("Llm")
class BaseLlmNode(BaseProcessorNode):
    category = "processor"
    color = "#f5de10"
    binding_kinds = {"llm": "llm"}

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # LLM: config schema must expose a 'model' field, and an llm binding must be present.
        errors = []
        cs = contract.config_schema
        if cs is None or "model" not in cs.model_fields:
            errors.append("LLM node config must define a 'model' field selecting which model to call")

        if not any(kind == DEFAULT_LANGFUSE_REF.kind for kind in binding_kinds.values()):
            errors.append(f"LLM node must declare a '{DEFAULT_LANGFUSE_REF.kind}' binding to reach a provider")

        return errors

@register_node("v1_llm_proc_1")
class v1LlmProcessor1(BaseLlmNode):
    contract = v1_llm_cntr # TODO: add your own contract
    label = "Processor: str -> str" 
    description = "Fixes grammar mistakes"

    async def execute(self, inputs, configs):
        
        parsed_configs = self.parse_config(configs)
        agent_name = parsed_configs.sentence

        parsed_inputs = self.parse_inputs(inputs)
        sentence = parsed_inputs["input"].sentence
        prompt = parsed_inputs["prompt"].sentence

        
        agent = self.get_resources("llm", model_id= agent_name, output_type=self.contract.output_slots["default"], prompt= prompt)

        from temporalio.exceptions import ApplicationError
        from pydantic_ai.exceptions import ModelHTTPError

        try:
            result = await agent.run(sentence)
        except ModelHTTPError as e:
            # 4xx from OpenRouter == bad/unknown model id: deterministic, don't retry.
            # Let 5xx propagate so Temporal retries the transient provider failure.
            if 400 <= e.status_code < 500:
                raise ApplicationError(
                    "llm agent not recognized or not supported",
                    non_retryable=True,
                ) from e
            raise
        
        return self.emit("default", result.output.model_dump())