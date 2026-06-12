from pydantic import BaseModel
from app.core.config import settings
from ..core.contract import NodeContract
from .common_contracts import TriggerOutput, SinkOutput

class FileRef(BaseModel):
    id: str
    bucket: str = settings.s3_bucket # The container the object lives in, for dev it is defaulted to
    key: str #  The object's full path/identifier within the bucke
    filename: str
    content_type: str
    size_bytes: int

v1_file_trigger_cntr = NodeContract(
    input_ports={},
    output_slots=["default"],
    output_schema=FileRef,
    config_schema=FileRef,  # config carries the FileRef, seeded at run start (like a user-input node)
)

# file-head sink: takes a FileRef in, reads a column, prints its first N rows.
# Reuses TriggerOutput as config: `name` = column to read, `number` = N (row count).
v1_file_head_sink_cntr = NodeContract(
    input_ports={"default": FileRef},
    output_schema=SinkOutput,
    output_slots=[],
    config_schema=TriggerOutput,
)
