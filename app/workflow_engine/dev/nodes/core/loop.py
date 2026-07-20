'''
v1Loop check whteher the sum of elements in a list is greater than a value that is configured by the user.
'''
from typing import TypeVar
from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from pydantic import BaseModel
from ...common_contracts import v1_loop_cntr
from ....core.contract import NodeContract

T = TypeVar("T", bound=BaseModel) # same as cpp template, T must be the input contract
# If in the future two differentinput types are needed:
# K = TypeVar("K", bound=BaseModel) # same as cpp template, T must be the input contract
# class BaseLoopNode(BaseNode, Generic[T, K]):
#    def parse_inputs(self, raw_inputs: dict) -> T | K:
# in execute
# if isinstanceof(self.parse_inputs(inputs), T):

@register_type("Loop")
class BaseLoopNode(BaseNode):
    category = "loop"
    color = "#0d9488"
    code_instructions = (
        "A Loop receives the current iteration's input fields as named arguments "
        "(from the `start` port on the first pass, the `loop` port afterwards), plus "
        "`configs` and `run_count` — the 1-based iteration number (1 on the first "
        "pass). Return a dict with EXACTLY ONE output slot: `break` to leave the loop "
        "or `continue` to run another iteration; its value is a dict matching that "
        "slot's schema fields. Use `run_count` to cap iterations. Example (a slot "
        "schema with an `items` field):\n"
        "  def run(items, configs, run_count):\n"
        '      over = sum(i["value"] for i in items) > configs["condition"]\n'
        '      slot = "break" if over or run_count >= configs["max_iters"] else "continue"\n'
        '      return {slot: {"items": items}}'
    )
    def parse_inputs(self, raw_inputs: dict) -> BaseModel: # ports: "start" (iter 1) and "loop" (iter 2+); prefer loop if present
        if raw_inputs.get("loop") is not None:
            return self.contract.input_ports["loop"].model_validate(raw_inputs["loop"])
        else:
            return self.contract.input_ports["start"].model_validate(raw_inputs["start"])

    def _status(self, raw_inputs: dict) -> str:
        if raw_inputs.get("loop") is not None:
            return "loop"
        else:
            return "start"
        
    def parse_start(self, raw_inputs: dict) -> BaseModel:
        return self.contract.input_ports["start"].model_validate(raw_inputs["start"])

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        errors = []
        if set(contract.input_ports) != {"start", "loop"}:
            errors.append(
                f"Loop node input ports must be exactly 'start' and 'loop', got {sorted(contract.input_ports)}"
            )
        if set(contract.output_slots) != {"break", "continue"}:
            errors.append(
                f"Loop node output slots must be exactly 'break' and 'continue', got {sorted(contract.output_slots)}"
            )

        return errors

    async def execute(self, inputs: dict, configs: dict, code_submission: str, run_count: int = 0):
        from temporalio.exceptions import ApplicationError

        run_count += 1
        helper = await self.user_node_helper(inputs, configs, code_submission, run_count)
        if helper["status"] != "ok":
            raise ApplicationError(helper["error"], non_retryable=True)
        code_output = helper["result"]          # {slot: already-resolved output}

        correct_output = {}

        if len(code_output.keys()) == 1:
            if "break" in code_output:
                correct_output = self.emit("break", code_output["break"])       # emit already returns {slot: value}
            elif "continue" in code_output:
                correct_output = self.emit("continue", code_output["continue"])
            else:
                raise ApplicationError(
                    f"Loop must emit on 'break' or 'continue', got {sorted(code_output)}",
                    non_retryable=True,
                )
        else:
            raise ApplicationError(
                f"Loop must emit exactly one output slot, got {sorted(code_output)}",
                non_retryable=True,
            )

        return (run_count, correct_output)

@register_node("v1_loop")
class v1Loop(BaseLoopNode):
    contract = v1_loop_cntr
    label = "Loop: int-list"
    description = "Routes to 'break' when sum(items) > condition or iters > max_iters, else 'continue'."
    config_labels = {"condition": "Condition (sum threshold)", "max_iters": "Max iterations"}

    async def execute(self, inputs: dict, configs:dict, run_count:int =0) -> tuple[int, dict]: # this function shoulnd't modify any input except for run_count
        run_count= run_count+1

        parsed_configs = self.parse_config(raw_config=configs)
        parsed_inputs = self.parse_inputs(inputs)  
     
        condition = parsed_configs.condition
        max_iters = parsed_configs.max_iters
        items = parsed_inputs.items

        integer = sum(box.value for box in items)

        if integer > condition or run_count > max_iters:
            output_slot = "break"
        else:
            output_slot = "continue"
        
        return (run_count, self.emit(output_slot, {"items": items}))