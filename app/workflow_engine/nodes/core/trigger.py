'''
trigger nodes: no inputs (or user inputs) -> 1 output

for v1 make two triggers:
1- input schema: None
   output schema: int and string

2- input schema: None
   output schema: int list

'''


from ..base import BaseNode
from ..catalog.registry import register_node
from ...schemas.common_contracts import v1_trigger_str_int_cntr, v1_trigger_int_list_cntr, v1_string_trigger_cntr

class BaseTriggerNode(BaseNode):
    category = "trigger"
    color = "#2f855a"

@register_node("v1_trigger_1")
class v1Trigger1(BaseTriggerNode):
    contract = v1_trigger_str_int_cntr
    label = "Trigger: str+int"
    description = "Emits { number, name }."

    async def execute(self, inputs={}, configs=None): # inputs by default is an empty dict because trigger has no inputs
        number = 10
        name = "nicola"
        return self.emit("default", {"number": number, "name": name})
    
@register_node("v1_trigger_2")
class v1Trigger2(BaseTriggerNode):
    contract = v1_trigger_int_list_cntr
    label = "Trigger: int-list"
    description = "Emits { items: int[] }."

    async def execute(self, inputs={}, configs=None): # inputs by default is an empty dict because trigger has no inputs

        return self.emit("default", {"items": [{"value": 1}, {"value": 2}, {"value": 3}]})


@register_node("v1_string_trigger")
class v1StringTrigger(BaseTriggerNode):
    contract = v1_string_trigger_cntr
    label = "Trigger: string"
    description = "Emits the string set in its config."
    config_labels = {"sentence": "Text"}

    async def execute(self, inputs={}, configs=None): # config carries the string to emit
        cfg = self.parse_config(configs)              # SingleString(sentence=...)
        return self.emit("default", {"sentence": cfg.sentence})



    