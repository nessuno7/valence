'''
v1Loop check whteher the sum of elements in a list is greater than a value that is configured by the user.
'''
from typing import Generic, TypeVar
from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_loop_cntr, IntListData
from ..schemas.file_schema import FileRef, folder_loop_cntr, FolderRef


T = TypeVar("T", bound=BaseModel) # same as cpp template, T must be the input contract
# If in the future two differentinput types are needed:
# K = TypeVar("K", bound=BaseModel) # same as cpp template, T must be the input contract
# class BaseLoopNode(BaseNode, Generic[T, K]):
#    def parse_inputs(self, raw_inputs: dict) -> T | K:
# in execute
# if isinstanceof(self.parse_inputs(inputs), T):


class BaseLoopNode(BaseNode):
    category = "loop"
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

    async def execute(self, inputs: dict, configs: dict, run_count: int = 0):
        ...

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

        integer = sum(items)

        if integer > condition or run_count > max_iters:
            output_slot = "break"
        else:
            output_slot = "continue"
        
        outputs = {}
        outputs[output_slot] = self.contract.output_slots[output_slot].model_validate({"items": items}).model_dump()

        return (run_count, {slot: data for slot, data in outputs.items()})
    

@register_node("folder_loop")
class BaseFolderLoop(BaseLoopNode):
    contract = folder_loop_cntr
    label = "Loop: files"
    description = "Routes to 'break' when all files have been processed"

    async def execute(self, inputs: dict, configs:dict, run_count:int =0) -> tuple[int, dict]: # this function shoulnd't modify any input except for run_count
        index = run_count

        run_count= run_count+1
        parsed_inputs = self.parse_inputs(inputs)
        status = self._status(inputs) # says whether we are starting or looping

        if status == "start":
            file_ref_list: list[FileRef] = parsed_inputs.files
            new_ref = None
        else: # status == "loop"
            file_ref_list = self.parse_start(raw_inputs=inputs).files
            new_ref = parsed_inputs # file just processed; belongs to the previously emitted slot (index-1)

        outputs = {}

        if run_count > len(file_ref_list): # all files have been emitted and processed
            if new_ref is not None and index - 1 >= 0:
                file_ref_list[index - 1] = new_ref # write back the last processed file
            outputs["break"] = self.contract.output_slots["break"].model_validate(FolderRef(files=file_ref_list)).model_dump() # the fully-processed folder
        else:
            outputs["continue"] = self.contract.output_slots["continue"].model_validate(file_ref_list[index]).model_dump() # emit one file at a time

        return (run_count, (index-1), new_ref,{slot: data for slot, data in outputs.items()})