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
    code_instructions = (
        "A Gate routes between its (2+) output slots. Your `run` receives each input "
        "port as a named argument (a dict of its fields) plus `configs`, and must "
        "return a dict with EXACTLY ONE output slot — the branch you route to — "
        "whose value is a dict matching that slot's schema fields. Example:\n"
        "  def run(default, configs):\n"
        '      slot = "geq" if default["number"] > configs["condition"] else "les"\n'
        '      return {slot: {"number": default["number"], "name": default["name"]}}'
    )

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        #  gate: ≥2 output slots
        if len(contract.output_slots) < 2:
            return [f"Gate node must have at least 2 output slots to route between, got {len(contract.output_slots)}"]
        return []
    
    async def execute(self, inputs: dict, configs: dict, code_submission: str):
        from temporalio.exceptions import ApplicationError
        code_output = await self._run_user_code(inputs, configs, code_submission)
        correct_output = {}

        if len(code_output.keys()) == 1:
            key = next(iter(code_output.keys()))
            try:
                correct_output = self.emit(key, code_output[key])
            except KeyError:
                raise ApplicationError(
                    f"Gate routed to unknown output slot {key!r}; valid slots are {sorted(self.contract.output_slots)}",
                    non_retryable=True,
                )
        else:
            raise ApplicationError(
                f"Gate must route to exactly one output slot, got {sorted(code_output)}",
                non_retryable=True,
            )

        return correct_output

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