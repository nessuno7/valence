'''
v1file_trigger takes in a file and emits a fileRef (inherits from both BaseFileNode and BaseTriggerNode)
'''

from ..base import BaseNode
from ..core.trigger import BaseTriggerNode
from ..core.processor import BaseProcessorNode
from ....nodes.registry import register_node, register_type
from ...file_schemas import v1_file_trigger_cntr, v1_file_filter_cntr, v1_grouping_cntr, v1_group_apply_cntr, FileRef


class BaseFileNode(BaseNode):
    color = "#0e7490"
    validate_config_at_build = False   # config (FileRef) is server-seeded at run start
    supported_formats = [".xls", ".xlsx",".csv", ".pdf", ".doc", ".docx", ".txt"]

    @classmethod
    def catalog_extra(cls) -> dict:
        # File-upload node: the UI renders an upload control instead of a config
        # form, so suppress configFields and advertise the accepted formats.
        return {"fileInput": True, "supportedFormats": cls.supported_formats, "configFields": []}

@register_type("File")
class BaseFileProcessorNode(BaseProcessorNode):
    """A processor that reads/writes files against the graph object store, so it binds
    the graph 'store' (s3). NOT a BaseFileNode — that marker wires in the upload UI and
    start-run seeding; these nodes consume an upstream file and emit a new one."""
    color = "#0d9488"                  # file-processor teal — distinct from file input (#0e7490) and folder (#b45309)
    binding_kinds = {"store": "s3"}
    code_instructions = (
        "A File node reads and writes tabular files as pandas DataFrames. A file "
        "input port arrives as a pandas DataFrame; non-file ports arrive as dicts of "
        "their fields, plus `configs`. Return a dict keyed by OUTPUT SLOT name; for a "
        "file output slot, put a pandas DataFrame as the value — the sandbox writes "
        "it and converts it to a file reference automatically. Example (filter rows):\n"
        "  def run(default, configs):\n"
        '      return {"default": default[default[configs["column"]] > configs["threshold"]]}'
    )

# this way validation becomes: if issubclass of BaseFileNode: is there a file uploaded for this nodeid?
# this means that file node is used just for file input
@register_node("v1_file_trigger") 
class v1FileTrigger(BaseFileNode, BaseTriggerNode):
    contract = v1_file_trigger_cntr
    category = "file"
    label = "File: input"
    description = "File input"
    supported_formats = [".xls", ".csv", ".xlsx"]

    async def execute(self, inputs: dict | None = None, configs: dict = None) -> dict:
        # `configs` is the FileRef seeded into node config by start_run.
        file_ref = self.parse_config(configs)              # -> validated FileRef instance
        return self.emit("default", file_ref)




# FileRef -> FileRef processor. Inherits BaseProcessorNode (category = "processor")
# and lives in file.py to keep file-aware nodes together. Deliberately NOT a
# BaseFileNode: that marker means "takes a user upload" and would wire in the
# upload UI + start_run validation + catalog special-case. This node consumes an
# upstream file and produces a new one.
@register_node("v1_file_filter")
class v1FileFilter(BaseFileProcessorNode):
    contract = v1_file_filter_cntr
    label = "File: filter rows"
    description = "Keeps rows where an integer column is greater than a threshold; emits a new file."
    config_labels = {"column": "Column name", "threshold": "Keep rows greater than"}

    # Sync def (blocking boto3 + pandas): node_runner runs non-async executes in a
    # thread, so this never stalls the worker's event loop — no per-node to_thread.
    def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps imported lazily so they never load in the
        # workflow sandbox — only here, inside the activity that runs us.
        import os
        from uuid import uuid4
        import pandas as pd
        from temporalio.exceptions import ApplicationError
        from ..other_functions._tabular import load_dataframe, require_column

        src = self.parse_inputs(inputs)["default"]   # FileRef from upstream
        cfg = self.parse_config(configs)             # FileFilterConfig: column, threshold

        store = self.get_resources("store")          # graph store (default MinIO unless overridden)
        df = load_dataframe(src, store)
        column, threshold = cfg.column, cfg.threshold
        require_column(df, column)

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
        return self.emit("default", new_ref)


@register_node("grouping_forma_sociale")
class v1FileGrouper(BaseFileProcessorNode):
    contract = v1_grouping_cntr
    label = "File: group by ragione sociale"
    description = ("Groups rows that refer to the same company (ragione sociale). "
                   "Emits one .xlsx: a 'Grouped' sheet with a group_id column, and a "
                   "'Review' sheet of uncertain pairs the rules couldn't auto-resolve.")
    config_labels = {"column": "Company-name column"}

    _XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    # Review sheet ordering: the real ask queue (within/cross) first, then the
    # review-only flags. Unknown kinds sink to the bottom.
    _KIND_ORDER = {"within": 0, "cross": 1, "tiny": 2, "ambiguous": 3}

    # Sync def (blocking boto3 + pandas/polars): node_runner runs non-async executes in
    # a thread, so this never stalls the worker's event loop — no per-node to_thread.
    def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps imported lazily so they never load in the
        # workflow sandbox — only here, inside the activity that runs us.
        import io
        import os
        from uuid import uuid4
        import pandas as pd
        import polars as pl
        from ..other_functions.demo_pipeline import pipeline as grouping
        from ..other_functions._tabular import load_dataframe, require_column

        src = self.parse_inputs(inputs)["default"]   # FileRef from upstream
        cfg = self.parse_config(configs)             # GroupingConfig: column

        store = self.get_resources("store")          # graph store (default MinIO unless overridden)
        pdf = load_dataframe(src, store)
        column = cfg.column
        require_column(pdf, column)

        # Run the vendored, polars-first entity-resolution pipeline. It returns the
        # input rows + a group_id, and the list of flagged (uncertain) pairs.
        df = pl.from_pandas(pdf).with_columns(pl.col(column).cast(pl.Utf8).fill_null(""))
        grouped, flagged = grouping.run(df, column)

        # --- Sheet 1: grouped rows -------------------------------------------------
        # group_id first, then the user's original columns, then the parse-derived
        # ones; drop the pipeline's purely-internal working columns.
        internal = {"idx", "norm"}
        ordered = ["group_id", *pdf.columns, "legal_form", "business_name", "descriptor"]
        keep: list[str] = []
        for c in ordered:
            if c in grouped.columns and c not in internal and c not in keep:
                keep.append(c)
        grouped_pd = grouped.select(keep).to_pandas()

        # --- Sheet 2: review queue -------------------------------------------------
        # Every flagged pair (within / cross / tiny / ambiguous), ask kinds first,
        # then highest-similarity first within a kind. `manual_decision` is an empty
        # column for the reviewer to fill in by hand (true/false).
        flagged_sorted = sorted(
            flagged, key=lambda f: (self._KIND_ORDER.get(f["kind"], 99), -f["score"])
        )
        review_cols = ["kind", "a", "a_form", "b", "b_form", "score", "decision"]
        review_pd = pd.DataFrame(flagged_sorted, columns=review_cols)
        review_pd["manual_decision"] = ""

        # One workbook, two sheets.
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            grouped_pd.to_excel(xl, sheet_name="Grouped", index=False)
            review_pd.to_excel(xl, sheet_name="Review", index=False)
        body = buf.getvalue()

        # file_keygen -> runs/{workflow_id}/{uuid}/<name>; call once per activity.
        out_filename = f"{os.path.splitext(src.filename)[0]}_grouped.xlsx"
        key = self.file_keygen(out_filename)
        store.upload(key, body, self._XLSX_MIME)

        new_ref = FileRef(
            id=uuid4().hex,            # logical id; no cloud_files DB row for derived files
            key=key,
            filename=out_filename,
            content_type=self._XLSX_MIME,
            size_bytes=len(body),
        )                              # bucket defaults to settings.s3_bucket (where upload wrote)
        return self.emit("default", new_ref)


@register_node("grouping_apply_decisions")
class v1FileGroupApply(BaseFileProcessorNode):
    contract = v1_group_apply_cntr
    label = "File: apply grouping review"
    description = ("Reads the reviewed grouping workbook (.xlsx) and re-clusters its "
                   "'Grouped' sheet from the human decisions in the 'Review' sheet "
                   "(yes = merge the pair, no/blank = leave separate).")

    _XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    # Sync def (blocking boto3 + pandas/polars): node_runner runs non-async executes in
    # a thread, so this never stalls the worker's event loop — no per-node to_thread.
    def execute(self, inputs, configs=None):
        # Heavy / non-deterministic deps imported lazily so they never load in the
        # workflow sandbox — only here, inside the activity that runs us.
        import io
        import os
        from uuid import uuid4
        import pandas as pd
        import polars as pl
        from temporalio.exceptions import ApplicationError
        from ..other_functions.demo_pipeline import pipeline as grouping

        src = self.parse_inputs(inputs)["default"]   # reviewed .xlsx FileRef

        ext = os.path.splitext(src.filename)[1].lower()
        if ext not in (".xls", ".xlsx"):
            # Deterministic: this node consumes the grouper's workbook, not a CSV.
            raise ApplicationError(
                f"Expected the reviewed .xlsx from the grouper, got '{ext}'",
                non_retryable=True,
            )

        store = self.get_resources("store")          # graph store (default MinIO unless overridden)
        # Missing object raises ClientError, classified non-retryable in node_runner.
        raw = store.download(src.key)

        sheets = pd.read_excel(io.BytesIO(raw), sheet_name=None)  # {name: DataFrame}
        if "Grouped" not in sheets or "Review" not in sheets:
            # Deterministic: wrong workbook shape, retrying won't help.
            raise ApplicationError(
                f"Workbook must have 'Grouped' and 'Review' sheets; got {list(sheets)}",
                non_retryable=True,
            )
        grouped_pd, review_pd = sheets["Grouped"], sheets["Review"]

        # Pure logic lives in the vendored package; node only does the Excel I/O.
        updated = grouping.apply_decisions(
            pl.from_pandas(grouped_pd), pl.from_pandas(review_pd)
        ).to_pandas()

        # Same two-sheet workbook: regrouped 'Grouped', review preserved verbatim
        # (decisions stay visible, and the file can be re-reviewed and re-applied).
        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine="openpyxl") as xl:
            updated.to_excel(xl, sheet_name="Grouped", index=False)
            review_pd.to_excel(xl, sheet_name="Review", index=False)
        body = buf.getvalue()

        # file_keygen -> runs/{workflow_id}/{uuid}/<name>; call once per activity.
        out_filename = f"{os.path.splitext(src.filename)[0]}_applied.xlsx"
        key = self.file_keygen(out_filename)
        store.upload(key, body, self._XLSX_MIME)

        new_ref = FileRef(
            id=uuid4().hex,            # logical id; no cloud_files DB row for derived files
            key=key,
            filename=out_filename,
            content_type=self._XLSX_MIME,
            size_bytes=len(body),
        )                              # bucket defaults to settings.s3_bucket (where upload wrote)
        return self.emit("default", new_ref)

