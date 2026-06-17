'''
Merger nodes takes more than one input and returns 1 output

for v1 make 1 merger
input port 1: input shcema: number and a string
input port 2: input shcema: int list

output schema: return int and string (summ all the list times the number), make this "old string has earned x amount of money"


'''

from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_merger_cntr

class BaseMergerNode(BaseNode):
    category = "merger"

@register_node("v1_merger")
class v1Merger(BaseMergerNode):
    contract = v1_merger_cntr
    label = "Merger"
    description = "Merges str+int and int-list streams."

    async def execute(self, inputs, configs=None):
        
        parsed_inputs = self.parse_inputs(inputs)
     
        items = parsed_inputs["int_list"].items
        number = parsed_inputs["str_int"].number
        name = parsed_inputs["str_int"].name

        for item in items:
            number = number+item

        if number >= 20:
            name = f"{name} number greater 20"
        else:
            name = f"{name} number smaller 20" # I modify the string here to make sure the condition in the gate that comes after if respected


        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"number": number, "name": name}).model_dump()

        return {slot: data for slot, data in outputs.items()}