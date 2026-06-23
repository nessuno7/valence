from .file import BaseFileNode
from .trigger import BaseTriggerNode
from ..schemas.file_schema import v1_folder_trigger_cntr, FolderRef
from .registry import register_node


# this node is used for a whole folder input
class BaseFolderNode(BaseFileNode):
    ...

@register_node("v1_folder_trigger") 
class v1FolderTrigger(BaseFolderNode, BaseTriggerNode):
    contract = v1_folder_trigger_cntr
    category = "folder"
    label = "Folder: input"
    description = "Folder input"
    supported_formats = [".xls", ".csv", ".xlsx"]

    async def execute(self, inputs: dict = {}, configs: dict = None) -> dict:
        # `configs` is the FileRef seeded into node config by start_run.
        file_ref_list: dict = self.parse_config(configs)              # -> list FileRef instance
        outputs = {}
        outputs["default"] = file_ref_list.model_dump()         # already a validated list FileRef (to the "default" slot schema)
        return {slot: data for slot, data in outputs.items()}