'''
user-INPUT nodes: no inputs from prev nodes -> only real time user inputs under config -> 1 output which is the config

NB: "user input" here = a node whose config is supplied by the end user at run time
(the executor parks it on a `provide_input` signal). This is DISTINCT from the
upcoming "user-defined" nodes (nodes a user authors from their own schemas/contracts).

for v1 make two user input nodes:
1- input schema: None
   output schema: int and string
   config schema: int and string

2- input schema: int list -> this is to add to a loop to test loop + user inputs
   output schema: int list
   config schema: int (multiplier)
'''

from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_user_input_trigger, v1_user_input_multiplier, v1_sentence_user_input_cntr
from ..core.trigger import BaseTriggerNode
from ....core.contract import NodeContract


@register_type("UserInput")
class BaseUserInputNode(BaseNode):
    category = "user_input"
    color = "#4c51bf"
    validate_config_at_build = False   # config is provided at runtime, not at build
    code_instructions = (
        "A User Input node works exactly like a Processor: each input port arrives as "
        "a named argument (a dict of its fields) plus `configs`, and you return a "
        "dict keyed by OUTPUT SLOT name with each value matching that slot's schema "
        "fields. The only difference is that `configs` is supplied by the end user at "
        "run time (the run pauses to collect it), not fixed when the node is built — "
        "so most user-input nodes build their output straight from `configs`. Example:\n"
        "  def run(configs):\n"
        '      return {"default": {"number": configs["number"], "name": configs["name"]}}'
    )

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # user_input: config not None
        return []

    async def execute(self, inputs: dict, configs: dict, code_submission: str):
        from temporalio.exceptions import ApplicationError

        helper = await self.user_node_helper(inputs, configs, code_submission)
        if helper["status"] != "ok":
            raise ApplicationError(helper["error"], non_retryable=True)
        code_output = helper["result"]          # {slot: already-resolved output}

        correct_output = {}
        for slot, output in code_output.items():
            correct_output |= self.emit(slot, output)   # emit already returns {slot: value}

        return correct_output

@register_node("v1_user_input_trigger")
class v1UserInputTrigger(BaseUserInputNode, BaseTriggerNode): # node that is both a user input and a trigger,
    # inherits from trigger so that it is recognised as valid trigger in graph validation
    # MRO lists BaseUserInputNode first → category resolves to "user_input", not "trigger".
    contract = v1_user_input_trigger
    label = "User input: str+int"
    description = "User-supplied { number, name }; acts as a trigger (no inputs)."
    config_labels = {"number": "Number", "name": "Name"}

    async def execute(self, inputs={}, configs=None): # order matches BaseNode.execute(inputs, configs); node_runner calls by keyword
        config = self.parse_config(configs)
        number = config.number
        name = config.name
        return self.emit("default", {"number": number, "name": name})


@register_node("v1_user_input_sentence_trigger")
class v1UserInputSentenceTrigger(BaseUserInputNode, BaseTriggerNode): # node that is both a user input and a trigger,
    # inherits from trigger so that it is recognised as valid trigger in graph validation
    # MRO lists BaseUserInputNode first → category resolves to "user_input", not "trigger".
    contract = v1_sentence_user_input_cntr
    label = "User input: str"
    description = "User-supplied { sentence }; acts as a trigger (no inputs)."
    config_labels = {"sentence": "Sentence"}

    async def execute(self, inputs={}, configs=None): # order matches BaseNode.execute(inputs, configs); node_runner calls by keyword
        config = self.parse_config(configs)
        sentence = config.sentence
        return self.emit("default", {"sentence": sentence})


@register_node("v1_user_input_multiplier")
class v1UserInputProc(BaseUserInputNode):
    contract = v1_user_input_multiplier
    label = "User input: int-list ×N"
    description = "Multiplies every item by the configured multiplier."
    config_labels = {"condition": "Multiplier"}

    async def execute(self, inputs: dict, configs: dict): # inputs by default is an empty dict because trigger has no inputs
        parsed_inputs = self.parse_inputs(inputs)
        parsed_config = self.parse_config(configs)

        items = [{"value": box.value * parsed_config.condition} for box in parsed_inputs["default"].items] # multiplying each
        return self.emit("default", {"items": items})
