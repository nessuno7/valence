'''
v1file_trigger takes in a file and emits a fileRef (inherits from both BaseFileNode and BaseTriggerNode)
'''

from .base import BaseNode
from .trigger import BaseTriggerNode
from .processor import BaseProcessorNode
from .registry import register_node
from ..schemas.file_schema import v1_file_trigger_cntr, v1_file_filter_cntr, FileRef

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
        outputs = {}
        outputs["default"] = file_ref.model_dump()         # already a validated FileRef (the "default" slot schema)
        return {slot: data for slot, data in outputs.items()}




# FileRef -> FileRef processor. Inherits BaseProcessorNode (category = "processor")
# and lives in file.py to keep file-aware nodes together. Deliberately NOT a
# BaseFileNode: that marker means "takes a user upload" and would wire in the
# upload UI + start_run validation + catalog special-case. This node consumes an
# upstream file and produces a new one.
@register_node("v1_file_filter")
class v1FileFilter(BaseProcessorNode):
    contract = v1_file_filter_cntr
    label = "File: filter rows"
    description = "Keeps rows where an integer column is greater than a threshold; emits a new file."
    config_labels = {"column": "Column name", "threshold": "Keep rows greater than"}

    async def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps imported lazily so they never load in the
        # workflow sandbox — only here, inside the activity that runs us.
        import io
        import os
        from uuid import uuid4
        import pandas as pd
        from temporalio.exceptions import ApplicationError
        from ...cloud_storage.object_store import get_object_store

        src = self.parse_inputs(inputs)["default"]   # FileRef from upstream
        cfg = self.parse_config(configs)             # FileFilterConfig: column, threshold

        store = get_object_store()
        # Missing object raises ClientError, classified non-retryable in node_runner.
        raw = store.download(src.key)

        ext = os.path.splitext(src.filename)[1].lower()
        if ext == ".csv":
            df = pd.read_csv(io.BytesIO(raw))
        elif ext in (".xls", ".xlsx"):
            df = pd.read_excel(io.BytesIO(raw))
        else:
            # Deterministic: the file format won't change on retry.
            raise ApplicationError(f"Cannot read tabular data from '{ext}' files", non_retryable=True)

        column, threshold = cfg.column, cfg.threshold
        if column not in df.columns:
            # Deterministic: wrong column name, retrying won't help.
            raise ApplicationError(
                f"Column '{column}' not found. Available columns: {list(df.columns)}",
                non_retryable=True,
            )

        # Deterministic: a non-numeric column can't be compared to an int threshold.
        try:
            col_values = pd.to_numeric(df[column])
        except (ValueError, TypeError) as e:
            raise ApplicationError(
                f"Column '{column}' is not numeric — cannot filter by '> {threshold}'",
                non_retryable=True,
            ) from e

        filtered = df[col_values > threshold]   # an empty result is a valid outcome, not an error

        # Derived files are written as CSV (lossless for tabular data, no Excel
        # writer engine needed). Keep the stem, swap the extension.
        out_filename = f"{os.path.splitext(src.filename)[0]}.csv"
        body = filtered.to_csv(index=False).encode()

        # file_keygen -> runs/{workflow_id}/{uuid}/<name>; call once per activity.
        key = self.file_keygen(out_filename)
        store.upload(key, body, "text/csv")

        new_ref = FileRef(
            id=uuid4().hex,            # logical id; no cloud_files DB row for derived files
            key=key,
            filename=out_filename,
            content_type="text/csv",
            size_bytes=len(body),
        )                              # bucket defaults to settings.s3_bucket (where upload wrote)
        outputs = {}
        outputs["default"] = new_ref.model_dump()          # already a validated FileRef (the "default" slot schema)
        return {slot: data for slot, data in outputs.items()}


