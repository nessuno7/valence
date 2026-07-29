'''
sink node is the last node of the graph

example sink v1:
input schema: int and str
output schema: none, no zlots (output_slots = [])
'''


from ..base import BaseNode
from ....nodes.registry import register_node, register_type
from ...common_contracts import v1_sink_cntr, v1_sentence_sink_cntr, int_collection_sink_cntr, v1_int_sink_cntr
from ...file_schemas import v1_file_head_sink_cntr, v1_file_download_sink_cntr, v1_folder_download_sink_cntr, FileRef, FolderRef
from ....core.contract import NodeContract


@register_type("sink")
class BaseSinkNode(BaseNode):
    category = "sink"
    color = "#c53030"
    code_instructions = (
        "A Sink is the terminal node — it has NO output slots. Your `run` receives "
        "each input port as a named argument (a dict of its fields) plus `configs`. "
        "Return a single flat dict of named fields to display in the run terminal "
        "(this is NOT keyed by output slot — there are none). Example:\n"
        "  def run(default, configs):\n"
        '      return {"number": default["number"], "name": default["name"]}'
    )

    @classmethod
    def check_structure(cls, contract: NodeContract, binding_kinds:dict) -> list[str]:
        # sink: output empty

        if len(contract.output_slots) > 0:
            return [f"Sink node must have no output slots, got {sorted(contract.output_slots)}"]
        return []
    
    async def execute(self, inputs: dict, configs: dict, code_submission: str):
        from temporalio.exceptions import ApplicationError

        code_output = await self._run_user_code(inputs, configs, code_submission)

        # sink output just returns the dict as data printed to the terminal, because sink has no output contract
        return code_output

class BaseCloudSinkNode(BaseSinkNode):
    """Terminal sink that persists its input file to the durable outputs/ prefix.
    `dest_prefix` is server-seeded into config at run start (not user input), so
    the catalog suppresses its config form fields."""
    validate_config_at_build = False   # dest_prefix is server-seeded at run start
    binding_kinds = {"store": "s3"}    # persists its input file to the graph object store

    @classmethod
    def catalog_extra(cls) -> dict:
        # dest_prefix is server-seeded at run start, not user input → no form.
        return {"configFields": []}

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
        
        print(f"number: {number},  name: {decision}")
        # Terminal payload: named fields shown to the user in the terminal (no
        # graph slots — a sink has no edges out).
        return {"number": number, "name": decision}


@register_node("v1_int_collection_sink")
class v1IntCollectionSink(BaseSinkNode):
    contract = int_collection_sink_cntr
    label = "Sink: int collection"
    description = "Terminal — prints a Collection[IntBox]'s values."

    async def execute(self, inputs, configs=None):
        parsed_inputs = self.parse_inputs(inputs)
        values = [box.value for box in parsed_inputs["default"].items]
        print(f"collection values: {values}")
        return {"values": values}


@register_node("v1_sentence_sink")
class v1SentenceSink(BaseSinkNode):
    contract = v1_sentence_sink_cntr
    label = "Sink"
    description = "Terminal node — prints sentence to backend stdout"
    
    async def execute(self, inputs, configs=None):
        
        parsed_inputs = self.parse_inputs(inputs)
    
        sentence = parsed_inputs["default"].sentence
        name = parsed_inputs["default"].name

        print(f"sentence: {sentence}, name: {name}")
        # Terminal payload: named fields shown to the user in the terminal (no
        # graph slots — a sink has no edges out).
        return {"sentence": sentence, "name": name}


@register_node("v1_int_sink")
class v1IntSink(BaseSinkNode):
    contract = v1_int_sink_cntr
    label = "Sink: int"
    description = "Terminal node — prints a single int to backend stdout."

    async def execute(self, inputs, configs=None):
        value = self.parse_inputs(inputs)["default"].value
        print(f"value: {value}")
        # Terminal payload: the single int, shown to the user in the terminal.
        return {"value": value}


@register_node("v1_file_head_sink")
class v1FileHeadSink(BaseSinkNode):
    contract = v1_file_head_sink_cntr
    binding_kinds = {"store": "s3"}    # reads the uploaded file from the graph object store
    label = "Sink: file column head"
    description = "Reads a column from an uploaded CSV/XLS and prints its first N rows."
    config_labels = {"name": "Column name", "number": "Number of rows"}
    supported_formats = [".csv", ".xls", ".xlsx", ".feather"]   # what load_dataframe reads

    async def execute(self, inputs, configs=None):
        from ..other_functions._tabular import load_dataframe, require_column

        file_ref = self.parse_inputs(inputs)["default"]   # FileRef from the file trigger
        cfg = self.parse_config(configs)                  # TriggerOutput: name=column, number=N

        store = self.get_resources("store")               # graph store (default MinIO unless overridden)
        df = load_dataframe(file_ref, store)
        column, n = cfg.name, cfg.number
        require_column(df, column)

        preview = df[column].head(n).to_string(index=False)
        print(preview)
        # Terminal payload: named fields shown to the user in the terminal.
        return {"column": column, "preview": preview}
    
@register_node("v1_file_download_sink")
class v1FileDownloadSink(BaseCloudSinkNode):
    contract = v1_file_download_sink_cntr
    label = "Sink: save file to cloud"
    description = "Saves the incoming file to durable cloud storage (overwriting the previous output), making it downloadable."

    _XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    @classmethod
    def catalog_extra(cls) -> dict:
        # dest_prefix is server-seeded (hidden); `format` is the one user-facing field.
        # Surfaced as a dropdown — left unset means "keep the incoming file as-is".
        # Built inline: nodes must not import the catalog module (import cycle).
        return {"configFields": [{
            "kind": "select",
            "name": "format",
            "label": "Download format",
            "options": ["csv", "xlsx"],
        }]}

    # Sync def (blocking boto3 + pandas when re-encoding): node_runner runs non-async
    # executes in a thread, so the download/encode never stalls the worker's event loop.
    def execute(self, inputs, configs=None):
        import io
        import os
        import pandas as pd
        from temporalio.exceptions import ApplicationError
        from ..other_functions._tabular import load_dataframe

        src = self.parse_inputs(inputs)["default"]   # FileRef from upstream
        cfg = self.parse_config(configs)             # OutputSinkConfig: dest_prefix (seeded) + optional format

        store = self.get_resources("store")          # graph store (default MinIO unless overridden)
        # Overwrite like uploads: clear any previous output for this node first.
        # dest_prefix is always a seeded "outputs/{graph_id}/{node_id}/" (never
        # empty), so this can't wipe the whole bucket.
        store.delete_prefix(cfg.dest_prefix)

        if cfg.format:
            # Re-encode to a user-friendly artifact — intermediates are .feather, and a
            # raw copy would download as .feather. load_dataframe reads csv/xls/xlsx/
            # feather; a non-tabular input raises non-retryably (nothing to encode).
            df = load_dataframe(src, store)
            stem = os.path.splitext(src.filename)[0]
            if cfg.format == "csv":
                body, filename, mime = df.to_csv(index=False).encode(), f"{stem}.csv", "text/csv"
            elif cfg.format == "xlsx":
                buf = io.BytesIO()
                with pd.ExcelWriter(buf, engine="openpyxl") as xl:
                    df.to_excel(xl, index=False)
                body, filename, mime = buf.getvalue(), f"{stem}.xlsx", self._XLSX_MIME
            else:
                # Deterministic: an unknown format won't become valid on retry.
                raise ApplicationError(f"Unsupported download format {cfg.format!r} (use 'csv' or 'xlsx')", non_retryable=True)
            dst_key = f"{cfg.dest_prefix}{filename}"
            store.upload(dst_key, body, mime)
            saved = FileRef(id=src.id, bucket=store.bucket, key=dst_key, filename=filename,
                            content_type=mime, size_bytes=len(body))
        else:
            # Keep original format: cheap server-side copy — no bytes through the
            # activity, and the only option for non-tabular files.
            dst_key = f"{cfg.dest_prefix}{src.filename}"
            store.copy(src.key, dst_key)
            saved = FileRef(id=src.id, bucket=src.bucket, key=dst_key, filename=src.filename,
                            content_type=src.content_type, size_bytes=src.size_bytes)

        print(f"Saved output to {dst_key}")
        # Terminal payload: a named "file" field holding the saved FileRef. Lands
        # in the workflow result (run.result); the download endpoint finds the
        # FileRef-shaped field and presigns its key.
        return {"file": saved.model_dump()}


@register_node("v1_folder_download_sink")
class v1FolderDownloadSink(BaseCloudSinkNode):
    contract = v1_folder_download_sink_cntr
    label = "Sink: save folder to cloud"
    description = "Zips every file in the incoming folder into a single downloadable archive in durable cloud storage (overwriting the previous output)."

    def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps imported lazily inside the activity.
        import io
        import os
        import uuid
        import zipfile
        from app.core.config import settings

        folder: FolderRef = self.parse_inputs(inputs)["default"]   # FolderRef from upstream
        cfg = self.parse_config(configs)                           # OutputSinkConfig: dest_prefix (server-seeded)

        store = self.get_resources("store")          # graph store (default MinIO unless overridden)

        # Build the archive in memory. Each file is fetched in turn (one file held
        # at a time), but the finished zip is held whole for the upload — fine for
        # the current per-folder cap; revisit if folders get much larger.
        buf = io.BytesIO()
        used: set[str] = set()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in folder.items:
                # De-dup arcnames so two files sharing a name don't clobber each
                # other on extraction (FolderRef carries no relative path).
                arcname, stem_ext, i = f.filename, os.path.splitext(f.filename), 1
                while arcname in used:
                    arcname = f"{stem_ext[0]} ({i}){stem_ext[1]}"
                    i += 1
                used.add(arcname)
                zf.writestr(arcname, store.download(f.key))
        data = buf.getvalue()

        # Overwrite like the file sink: clear any previous output for this node,
        # then upload the new archive. dest_prefix is always a seeded
        # "outputs/{graph_id}/{node_id}/" (never empty), so this can't wipe the bucket.
        store.delete_prefix(cfg.dest_prefix)
        zip_name = "folder.zip"
        dst_key = f"{cfg.dest_prefix}{zip_name}"
        store.upload(dst_key, data, content_type="application/zip")

        saved = FileRef(
            id=uuid.uuid4().hex,
            bucket=store.bucket,
            key=dst_key,
            filename=zip_name,
            content_type="application/zip",
            size_bytes=len(data),
        )
        print(f"Saved folder archive ({len(folder.items)} files) to {dst_key}")
        # Same shape as the file sink: a FileRef-shaped field in the result so the
        # download endpoint finds it and presigns the .zip.
        return {"archive": saved.model_dump()}