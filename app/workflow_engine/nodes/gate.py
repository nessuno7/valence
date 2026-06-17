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
    category = "gate"

@register_node("v1_gate")
class v1Gate(BaseGateNode):
    contract = v1_gate_cntr
    label = "Gate"
    description = "Routes to 'geq' if number > condition else 'les'."
    config_labels = {"condition": "Condition (threshold)"}

    async def execute(self, inputs, configs): # configs here is not none
        parsed_configs = self.parse_config(raw_config=configs)
        parsed_inputs = self.parse_inputs(inputs)
     
        number = parsed_inputs["default"].number
        name = parsed_inputs["default"].name

        if number > parsed_configs.condition:
            output_slot = "geq"
        else:
            output_slot = "les"

        outputs = {}
        outputs[output_slot] = self.contract.output_slots[output_slot].model_validate({"number": number, "name": name}).model_dump()

        return {slot: data for slot, data in outputs.items()}