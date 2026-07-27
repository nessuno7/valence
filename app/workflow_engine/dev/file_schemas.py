from pydantic import BaseModel
from app.core.config import settings
from ..core.contract import NodeContract
from .common_contracts import TriggerOutput
from .map_schemas import Collection
from ..schemas.registry import register_schema
from ..contracts.registry import register_contract

@register_schema("FileRef")
class FileRef(BaseModel):
    id: str
    bucket: str = settings.s3_bucket # The container the object lives in, for dev it is defaulted to
    key: str #  The object's full path/identifier within the bucke
    filename: str
    content_type: str
    size_bytes: int


v1_file_trigger_cntr = register_contract("v1_file_trigger_cntr", NodeContract(
    input_ports={},
    output_slots={"default": FileRef},
    config_schema=FileRef,  # config carries the FileRef, seeded at run start (like a user-input node)
))

# file-head sink: takes a FileRef in, reads a column, prints its first N rows.
# Reuses TriggerOutput as config: `name` = column to read, `number` = N (row count).
v1_file_head_sink_cntr = register_contract("v1_file_head_sink_cntr", NodeContract(
    input_ports={"default": FileRef},
    output_slots={},  # terminal sink: no graph edges out, payload travels via the envelope
    config_schema=TriggerOutput,
))

@register_schema("FileFilterConfig")
class FileFilterConfig(BaseModel):
    column: str    # name of the integer column to test
    threshold: int # keep rows where column > threshold

# file-row filter (FileRef -> FileRef processor): takes a FileRef in, keeps the
# rows whose integer `column` is greater than `threshold`, writes the result as a
# new derived object, and emits a fresh FileRef. Not a BaseFileNode — it consumes
# an upstream file, it doesn't take a user upload.
v1_file_filter_cntr = register_contract("v1_file_filter_cntr", NodeContract(
    input_ports={"default": FileRef},
    output_slots={"default": FileRef},
    config_schema=FileFilterConfig,
))

@register_schema("GroupingConfig")
class GroupingConfig(BaseModel):
    column: str    # name of the company-name (ragione sociale) column to group on

# ragione-sociale grouper (FileRef -> FileRef processor): runs the vendored
# entity-resolution pipeline over `column` and emits a single .xlsx with two
# sheets — the grouped rows (with a group_id) and the pairs the rules couldn't
# auto-resolve, queued for human review.
v1_grouping_cntr = register_contract("v1_grouping_cntr", NodeContract(
    input_ports={"default": FileRef},
    output_slots={"default": FileRef},
    config_schema=GroupingConfig,
))

# apply-grouping-review (FileRef -> FileRef processor): takes the reviewed .xlsx
# produced by the grouper (a 'Grouped' sheet + a 'Review' sheet with the human's
# decisions) and re-clusters the grouped rows from those decisions, emitting a
# fresh workbook. No config — sheet names and the decision column are fixed by
# the grouper's output format.
v1_group_apply_cntr = register_contract("v1_group_apply_cntr", NodeContract(
    input_ports={"default": FileRef},
    output_slots={"default": FileRef},
))

@register_schema("OutputSinkConfig")
class OutputSinkConfig(BaseModel):
    dest_prefix: str  # server-seeded at run start: "outputs/{graph_id}/{node_id}/"


@register_schema("FileDownloadSinkConfig")
class FileDownloadSinkConfig(OutputSinkConfig):
    # User-chosen download format, file sink only (the folder sink always zips, so it
    # keeps the format-less OutputSinkConfig). Re-encode the tabular input to
    # "csv"/"xlsx" so the artifact isn't a raw .feather intermediate. None -> keep the
    # incoming file verbatim (cheap server-side copy; the only option for non-tabular).
    format: str | None = None

# file output/download sink (terminal): copies the incoming file to its durable
# outputs/{graph_id}/{node_id}/ prefix, overwriting any previous output for this
# node — so it survives run cleanup and stays downloadable. `dest_prefix` is seeded
# by start_run (server-controlled, not user input); the catalog hides it. `format`
# is the only user-facing field (re-encode on save; see FileDownloadSinkConfig).
v1_file_download_sink_cntr = register_contract("v1_file_download_sink_cntr", NodeContract(
    input_ports={"default": FileRef},
    output_slots={},  # terminal sink: no graph edges out, payload travels via the envelope
    config_schema=FileDownloadSinkConfig,
))

FolderRef = register_schema("FolderRef")(Collection[FileRef]) # allows for easy mapping of files in a folder

v1_folder_trigger_cntr = register_contract("v1_folder_trigger_cntr", NodeContract(
    input_ports={},
    output_slots={"default": FolderRef},
    config_schema=FolderRef,
))

# folder output/download sink (terminal): zips every file in the incoming folder
# into a single archive under the durable outputs/{graph_id}/{node_id}/ prefix,
# overwriting any previous output — so it survives run cleanup and downloads as
# one .zip. Mirrors v1_file_download_sink; reuses OutputSinkConfig (dest_prefix
# is server-seeded at run start, hidden by the catalog).
v1_folder_download_sink_cntr = register_contract("v1_folder_download_sink_cntr", NodeContract(
    input_ports={"default": FolderRef},
    output_slots={},  # terminal sink: no graph edges out, payload travels via the envelope
    config_schema=OutputSinkConfig,
))
