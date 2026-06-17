'''
sink node is the last node of the graph

example sink v1:
input schema: int and str
output schema: none, no zlots (output_slots = [])
'''


from .base import BaseNode
from .registry import register_node
from pydantic import BaseModel
from ..schemas.common_contracts import v1_sink_cntr
from ..schemas.file_schema import v1_file_head_sink_cntr, v1_file_download_sink_cntr, FileRef

class BaseSinkNode(BaseNode):
    category = "sink"

class BaseCloudSinkNode(BaseSinkNode):
    """Terminal sink that persists its input file to the durable outputs/ prefix.
    `dest_prefix` is server-seeded into config at run start (not user input), so
    the catalog suppresses its config form fields (see catalog.py)."""
    pass

@register_node("v1_sink")
class v1Sink(BaseSinkNode):
    contract = v1_sink_cntr
    label = "Sink"
    description = "Terminal node — prints to backend stdout."
    
    async def execute(self, inputs, configs=None):
        
        parsed_inputs = self.parse_inputs(inputs)
    
        number = parsed_inputs["default"].number
        decision = parsed_inputs["default"].name # At this point the string should contain name + stagista + result of if-else gate
                                                 # Port is still default even if in previous gate returns leq and geq 
                                                 # Mapping is handled by edges 
        
        message = f"number: {number},  name: {decision}"
        print(message)
        outputs = {}
        outputs["default"] = message  # terminal/frontend output: the message shown to the user (SinkOutput is an empty marker schema)

        return {slot: data for slot, data in outputs.items()} # return empty dict because the hdnaler will expect a dict (avoids exception handling)


@register_node("v1_file_head_sink")
class v1FileHeadSink(BaseSinkNode):
    contract = v1_file_head_sink_cntr
    label = "Sink: file column head"
    description = "Reads a column from an uploaded CSV/XLS and prints its first N rows."
    config_labels = {"name": "Column name", "number": "Number of rows"}

    async def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps are imported lazily so they never load
        # in the workflow sandbox — only here, inside the activity that runs us.
        import io
        import os
        import pandas as pd
        from temporalio.exceptions import ApplicationError
        from ...cloud_storage.object_store import get_object_store

        file_ref = self.parse_inputs(inputs)["default"]   # FileRef from the file trigger
        cfg = self.parse_config(configs)                  # TriggerOutput: name=column, number=N

        # Pull the bytes; a missing object raises ClientError, classified
        # non-retryable in node_runner.
        raw = get_object_store().download(file_ref.key)

        ext = os.path.splitext(file_ref.filename)[1].lower()
        if ext == ".csv":
            df = pd.read_csv(io.BytesIO(raw))
        elif ext in (".xls", ".xlsx"):
            df = pd.read_excel(io.BytesIO(raw))
        else:
            # Deterministic: the file format won't change on retry.
            raise ApplicationError(f"Cannot read tabular data from '{ext}' files", non_retryable=True)

        column, n = cfg.name, cfg.number
        if column not in df.columns:
            # Deterministic: wrong column name, retrying won't help.
            raise ApplicationError(
                f"Column '{column}' not found. Available columns: {list(df.columns)}",
                non_retryable=True,
            )

        preview = df[column].head(n).to_string(index=False)
        print(preview)
        outputs = {}
        outputs["default"] = preview  # terminal sink; slot schema is the empty SinkOutput, so emit the raw preview
        return {slot: data for slot, data in outputs.items()}
    
@register_node("v1_file_download_sink")
class v1FileDownloadSink(BaseCloudSinkNode):
    contract = v1_file_download_sink_cntr
    label = "Sink: save file to cloud"
    description = "Saves the incoming file to durable cloud storage (overwriting the previous output), making it downloadable."

    async def execute(self, inputs, configs=None):
        # boto3 is non-deterministic / heavy → import lazily inside the activity.
        from ...cloud_storage.object_store import get_object_store

        src = self.parse_inputs(inputs)["default"]   # FileRef from upstream
        cfg = self.parse_config(configs)             # OutputSinkConfig: dest_prefix (server-seeded)

        store = get_object_store()
        # Overwrite like uploads: clear any previous output for this node, then
        # copy the new file in. Server-side copy — no bytes through the activity.
        # dest_prefix is always a seeded "outputs/{graph_id}/{node_id}/" (never
        # empty), so this can't wipe the whole bucket.
        store.delete_prefix(cfg.dest_prefix)
        dst_key = f"{cfg.dest_prefix}{src.filename}"
        store.copy(src.key, dst_key)

        saved = FileRef(
            id=src.id,
            bucket=src.bucket,
            key=dst_key,
            filename=src.filename,
            content_type=src.content_type,
            size_bytes=src.size_bytes,
        )
        print(f"Saved output to {dst_key}")
        # Lands in the workflow result (run.result) so a download endpoint can
        # presign this key on demand.
        outputs = {}
        outputs["default"] = saved.model_dump()  # emit the FileRef payload, not the empty SinkOutput schema
        return {slot: data for slot, data in outputs.items()}