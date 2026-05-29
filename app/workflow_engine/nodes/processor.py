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


@register_node("v1_preproc_1")
class v1Preprocessor1(BaseNode):
    contract = v1_processor_str_int_cntr

    async def execute(self, inputs): # inputs by default is an empty dict because trigger has no inputs
        
        parsed_inputs = self.parse_inputs(inputs)
     
        number = parsed_inputs["default"].number*2 
        name = f"Stagista: {parsed_inputs["default"].name}"
        output = self.contract.output_schema.model_validate({"number": number, "name": name})

        return {self.contract.output_slots[0]: output.model_dump()}
    

@register_node("v1_preproc_2")
class v1Preprocessor1(BaseNode):
    contract = v1_processor_int_list_cntr

    async def execute(self, inputs): # inputs by default is an empty dict because trigger has no inputs
        
        parsed_inputs = self.parse_inputs(inputs)
     
        items = parsed_inputs["default"].items

        for item in items:
            item = item *2
        
        output = self.contract.output_schema.model_validate({"items": items})

        return {self.contract.output_slots[0]: output.model_dump()}
    


