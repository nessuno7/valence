'''
sink node is the last node of the graph

example sink v1:
input schema: int and str
output schema: none, no zlots (output_slots = [])
'''


from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_sink_cntr

class BaseSinkNode(BaseNode):
    category = "sink"

@register_node("v1_sink")
class v1Sink(BaseSinkNode):
    contract = v1_sink_cntr
    label = "Sink"
    description = "Terminal node — prints to backend stdout."
    
    async def execute(self, inputs, configs=None):
        
        parsed_inputs = self.parse_inputs(inputs)
    
        number = parsed_inputs["default"].number
        decision = parsed_inputs["default"].name # At this point the string should contain name + stagista + result of if-else gate
                                                 # Port is still default even if in previous gate returns leq and geq 
                                                 # Mapping is handled by edges 
        
        print(f"number: {number},  name: {decision}")

        return {"output": f"number: {number},  name: {decision}"} # return empty dict because the hdnaler will expect a dict (avoids exception handling)