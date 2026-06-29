"""Shared tabular-file helpers for file/sink nodes.

All heavy / non-deterministic deps (pandas, boto) are imported lazily inside the
functions so this module adds nothing to the workflow-sandbox import graph.
"""
from pydantic import BaseModel

def load_dataframe(file_ref):
    """Download a FileRef's object and read it into a pandas DataFrame.
    Raises a non-retryable ApplicationError for unreadable formats."""
    import io
    import os
    import pandas as pd
    from temporalio.exceptions import ApplicationError
    from ....cloud_storage.object_store import get_object_store

    # Missing object raises ClientError, classified non-retryable in node_runner.
    raw = get_object_store().download(file_ref.key)
    ext = os.path.splitext(file_ref.filename)[1].lower()
    if ext == ".csv":
        return pd.read_csv(io.BytesIO(raw))
    if ext in (".xls", ".xlsx"):
        return pd.read_excel(io.BytesIO(raw))
    # Deterministic: the file format won't change on retry.
    raise ApplicationError(f"Cannot read tabular data from '{ext}' files", non_retryable=True)


def require_column(df, column: str):
    """Raise a non-retryable ApplicationError if `column` is absent."""
    from temporalio.exceptions import ApplicationError

    if column not in df.columns:
        # Deterministic: wrong column name, retrying won't help.
        raise ApplicationError(
            f"Column '{column}' not found. Available columns: {list(df.columns)}",
            non_retryable=True,
        )
    
def get_agent(name: str, output_type: type[BaseModel], prompt: str):
    from ....langfuse_client.langfuse_client import get_langfuse_client

    client = get_langfuse_client()
    return client.return_agent(name, output_type, prompt)