from .file import BaseFileNode
from ...file_schemas import v1_folder_trigger_cntr, FolderRef
from ....nodes.registry import register_node, register_type


# this node is used for a whole folder input
@register_type("FolderInput")
class BaseFolderNode(BaseFileNode):
    color = "#b45309"   # override BaseFileNode's teal; inherits its catalog_extra
    category = "folder"
    _seed_schema = FolderRef
    _seed_contract_hint = "v1_folder_trigger_cntr"


@register_node("v1_folder_trigger")
class v1FolderTrigger(BaseFolderNode):
    contract = v1_folder_trigger_cntr
    label = "Folder: input"
    description = "Folder input"
    supported_formats = [".xls", ".csv", ".xlsx"]
    # emitted_formats mirrors supported_formats (BaseFileNode.__init_subclass__);
    # execute inherited from BaseExternalInputNode: re-emits the seeded FolderRef as-is.
