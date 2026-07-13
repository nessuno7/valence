'''
Gate nodes allow for if-else logic
single input -> multiple outputs

for v1 make 1 gate:
input schema: int and string
output schema: int and string
    slot 1: int => x: "geq"
    slot 2: int < : "les"

'''

from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_gate_cntr
from ....core.contract import NodeContract


@register_type("Gate")
class BaseGateNode(BaseNode):
    category = "gate"
    color = "#b7791f"

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        #  gate: ≥2 output slots
        if len(contract.output_slots) < 2:
            return [f"Gate node must have at least 2 output slots to route between, got {len(contract.output_slots)}"]
        return []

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

        return self.emit(output_slot, {"number": number, "name": name})