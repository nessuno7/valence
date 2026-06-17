'''
single input -> single output

for v1 make two processors:
1- input schema: number and a string, doubles the number, adds a name to the string
   output schema: number and string

2- input schema: a int list, multiplies all elemtn in the list by 2
   output schema: a int list
'''

from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_processor_str_int_cntr, v1_processor_int_list_cntr

class BaseProcessorNode(BaseNode):
    category = "processor"

@register_node("v1_proc_1")
class v1Processor1(BaseProcessorNode):
    contract = v1_processor_str_int_cntr
    label = "Processor: str+int"
    description = "Doubles number, prefixes name."

    async def execute(self, inputs, configs=None):

        parsed_inputs = self.parse_inputs(inputs)

        number = parsed_inputs["default"].number*2
        name = f"Stagista: {parsed_inputs['default'].name}"
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"number": number, "name": name}).model_dump()

        return {slot: data for slot, data in outputs.items()}


@register_node("v1_proc_2")
class v1Processor2(BaseProcessorNode):
    contract = v1_processor_int_list_cntr
    label = "Processor: int-list"
    description = "Doubles every item."

    async def execute(self, inputs, configs=None):

        parsed_inputs = self.parse_inputs(inputs)

        items = [item * 2 for item in parsed_inputs["default"].items]
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"items": items}).model_dump()

        return {slot: data for slot, data in outputs.items()}
    