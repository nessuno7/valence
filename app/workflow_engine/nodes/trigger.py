'''
trigger nodes: no inputs (or user inputs) -> 1 output

for v1 make two triggers:
1- input schema: None
   output schema: int and string

2- input schema: None
   output schema: int list

'''


from .base import BaseNode
from .registry import register_node
from ..schemas.common_contracts import v1_trigger_str_int_cntr, v1_trigger_int_list_cntr

class BaseTriggerNode(BaseNode):
    category = "trigger"

@register_node("v1_trigger_1")
class v1Trigger1(BaseTriggerNode):
    contract = v1_trigger_str_int_cntr
    label = "Trigger: str+int"
    description = "Emits { number, name }."

    async def execute(self, inputs={}, configs=None): # inputs by default is an empty dict because trigger has no inputs
        number = 10
        name = "nicola"
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"number": number, "name": name}).model_dump()

        return {slot: data for slot, data in outputs.items()}
    
@register_node("v1_trigger_2")
class v1Trigger2(BaseTriggerNode):
    contract = v1_trigger_int_list_cntr
    label = "Trigger: int-list"
    description = "Emits { items: int[] }."

    async def execute(self, inputs={}, configs=None): # inputs by default is an empty dict because trigger has no inputs
        
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"items": [1,2,3]}).model_dump()

        return {slot: data for slot, data in outputs.items()}



    