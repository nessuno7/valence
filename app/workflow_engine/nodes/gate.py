'''
Gate nodes allow for if-else logic
single input -> multiple outputs

for v1 make 1 gate:
input schema: int and string
output schema: int and string
    slot 1: int => x: "geq"
    slot 2: int < : "les"

'''

from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_gate_cntr


class BaseGateNode(BaseNode):
    ...

@register_node("v1_gate")
class v1Gate(BaseGateNode):
    contract = v1_gate_cntr

    async def execute(self, inputs): # inputs by default is an empty dict because trigger has no inputs
        
        parsed_inputs = self.parse_inputs(inputs)
     
        number = parsed_inputs["default"].number
        name = parsed_inputs["default"].name

        if number > 20:
            output_slot = "geq"
        else:
            output_slot = "les"

        output = self.contract.output_schema.model_validate({"number": number, "name": name})

        return {output_slot: output.model_dump()}