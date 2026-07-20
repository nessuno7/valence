'''
single input -> single output

for v1 make two processors:
1- input schema: number and a string, doubles the number, adds a name to the string
   output schema: number and string

2- input schema: a int list, multiplies all elemtn in the list by 2
   output schema: a int list
'''

from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_processor_str_int_cntr, v1_processor_int_list_cntr, int_double_cntr


@register_type("Processor")
class BaseProcessorNode(BaseNode):
    category = "processor"
    color = "#2b6cb0"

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
    """
    Runner side stays symmetric:
    raw = json.loads(Path("/sandbox/input/input.json").read_text())
    inputs  = rehydrate(raw["inputs"])
    configs = raw["configs"]
    result  = solution.run(inputs, configs)
    """



        


@register_node("v1_proc_1")
class v1Processor1(BaseProcessorNode):
    contract = v1_processor_str_int_cntr
    label = "Processor: str+int"
    description = "Doubles number, prefixes name."

    async def execute(self, inputs, configs=None):

        parsed_inputs = self.parse_inputs(inputs)

        number = parsed_inputs["default"].number*2
        name = f"Stagista: {parsed_inputs['default'].name}"
        return self.emit("default", {"number": number, "name": name})


@register_node("v1_proc_2")
class v1Processor2(BaseProcessorNode):
    contract = v1_processor_int_list_cntr
    label = "Processor: int-list"
    description = "Doubles every item."

    async def execute(self, inputs, configs=None):

        parsed_inputs = self.parse_inputs(inputs)

        items = [{"value": box.value * 2} for box in parsed_inputs["default"].items]
        return self.emit("default", {"items": items})


@register_node("v1_int_double")
class v1IntDouble(BaseProcessorNode):
    contract = int_double_cntr
    label = "Processor: double (IntBox)"
    description = "Doubles a single { value } — the per-element body of a map."

    async def execute(self, inputs, configs=None):
        parsed_inputs = self.parse_inputs(inputs)
        return self.emit("default", {"value": parsed_inputs["default"].value * 2})
    