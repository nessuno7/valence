'''
v1file_trigger takes in a file and emits a fileRef (inherits from both BaseFileNode and BaseTriggerNode)
'''

from .base import BaseNode
from .trigger import BaseTriggerNode
from .registry import register_node
from ..schemas.file_schema import v1_file_trigger_cntr, FileRef

class BaseFileNode(BaseNode):
    supported_formats = [".xls", ".xlsx",".csv", ".pdf", ".doc", ".docx", ".txt"]
    pass

# this way validation becomes: if issubclass of BaseFileNode: is there a file uploaded for this nodeid?
# this means that file node is used just for file input
@register_node("v1_file_trigger") 
class v1FileTrigger(BaseFileNode, BaseTriggerNode):
    contract = v1_file_trigger_cntr
    category = "file"
    label = "File: input"
    description = "File input"
    supported_formats = [".xls", ".csv", ".xlsx"]

    async def execute(self, inputs: dict = {}, configs: dict = None) -> dict:
        # `configs` is the FileRef seeded into node config by start_run.
        file_ref = self.parse_config(configs)              # -> FileRef instance
        return {self.contract.output_slots[0]: file_ref.model_dump()}


