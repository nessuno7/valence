'''
user input nodes: no inputs from prev nodes -> only real time user inputs under config -> 1 output which is the config

for v1 make two user input nodes:
1- input schema: None
   output schema: int and string
   config schema: int and string

2- input schema: int list -> this is to add to a loop to test loop + user inputs
   output schema: int list
   config schema: int (multiplier)
'''

from .base import BaseNode
from .registry import register_node
from ..schemas.common_contracts import v1_user_input_trigger, v1_user_input_multiplier
from .trigger import BaseTriggerNode

class BaseUserNode(BaseNode):
    category = "user"

@register_node("v1_user_trigger")
class v1UserTrigger(BaseUserNode, BaseTriggerNode): # node that is both a user input and a trigger,
    # inherits from trigger so that it is recognised as valid trigger in graph validation
    # MRO lists BaseUserNode first → category resolves to "user", not "trigger".
    contract = v1_user_input_trigger
    label = "User input: str+int"
    description = "User-supplied { number, name }; acts as a trigger (no inputs)."
    config_labels = {"number": "Number", "name": "Name"}

    async def execute(self, inputs={}, configs=None): # order matches BaseNode.execute(inputs, configs); node_runner calls by keyword
        config = self.parse_config(configs)
        number = config.number
        name = config.name
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"number": number, "name": name}).model_dump()

        return {slot: data for slot, data in outputs.items()}
    

@register_node("v1_user_multiplier")
class v1UserProc(BaseUserNode):
    contract = v1_user_input_multiplier
    label = "User input: int-list ×N"
    description = "Multiplies every item by the configured multiplier."
    config_labels = {"condition": "Multiplier"}

    async def execute(self, inputs: dict, configs: dict): # inputs by default is an empty dict because trigger has no inputs
        parsed_inputs = self.parse_inputs(inputs)
        parsed_config = self.parse_config(configs)

        items = [item * parsed_config.condition for item in parsed_inputs["default"].items] # multiplying each
        outputs = {}
        outputs["default"] = self.contract.output_slots["default"].model_validate({"items": items}).model_dump()

        return {slot: data for slot, data in outputs.items()}