from .file import BaseFileNode
from ..core.trigger import BaseTriggerNode
from ...file_schemas import v1_folder_trigger_cntr
from ....nodes.registry import register_node


# this node is used for a whole folder input
class BaseFolderNode(BaseFileNode):
    color = "#b45309"   # override BaseFileNode's teal; inherits its catalog_extra

@register_node("v1_folder_trigger")
class v1FolderTrigger(BaseFolderNode, BaseTriggerNode):
    contract = v1_folder_trigger_cntr
    category = "folder"
    label = "Folder: input"
    description = "Folder input"
    supported_formats = [".xls", ".csv", ".xlsx"]
    # execute inherited from BaseExternalInputNode: re-emits the seeded FolderRef as-is.