from ..core.processor import BaseProcessorNode 
from ..catalog.registry import register_node
from ...schemas.common_contracts import v1_llm_cntr



class BaseLlmNode(BaseProcessorNode):
    category = "processor"
    color = "#f5de10"

@register_node("v1_llm_proc_1")
class v1LlmProcessor1(BaseLlmNode):
    contract = v1_llm_cntr # TODO: add your own contract
    label = "Processor: str -> str" 
    description = "Fixes grammar mistakes"

    async def execute(self, inputs, configs):
        from ..other_functions._tabular import get_agent
        
        parsed_configs = self.parse_config(configs)
        agent_name = parsed_configs.agent_name

        parsed_inputs = self.parse_inputs(inputs)
        sentence = parsed_inputs["input"].sentence
        prompt = parsed_inputs["prompt"].sentence

        agent = get_agent(
            name=agent_name,
            output_type=self.contract.output_slots["default"], # a BaseModel
            prompt=prompt
        )

        result = await agent.run(sentence) 
        
        return self.emit("default", result.output.model_dump())