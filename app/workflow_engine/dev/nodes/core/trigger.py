'''
trigger nodes: no inputs (or user inputs) -> 1 output

for v1 make two triggers:
1- input schema: None
   output schema: int and string

2- input schema: None
   output schema: int list

'''


from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_trigger_str_int_cntr, v1_trigger_int_list_cntr, v1_string_trigger_cntr
from ....core.contract import NodeContract


@register_type("Trigger")
class BaseTriggerNode(BaseNode):
    category = "trigger"
    color = "#2f855a"
    code_instructions = (
        "A Trigger starts a graph and has no input ports, so `run` takes only "
        "`configs` (a dict). Return a dict keyed by your single OUTPUT SLOT name, "
        "whose value is a dict matching that slot's schema fields. Example — slot "
        "`default` with fields {number, name}:\n"
        "  def run(configs):\n"
        '      return {"default": {"number": 10, "name": "nicola"}}'
    )

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # trigger: input empty
        if len(contract.input_ports) > 0:
            return [f"Trigger node must have no input ports, got {sorted(contract.input_ports)}"]
        return []
    
    async def execute(self, code_submission: str, inputs={}, configs=None):
        from temporalio.exceptions import ApplicationError

        helper = await self.user_node_helper(inputs, configs, code_submission)
        if helper["status"] != "ok":
            raise ApplicationError(helper["error"], non_retryable=True)
        code_output = helper["result"]          # {slot: already-resolved output}

        correct_output = {}
        for slot, output in code_output.items():
            correct_output |= self.emit(slot, output)   # emit already returns {slot: value}

        return correct_output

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



    