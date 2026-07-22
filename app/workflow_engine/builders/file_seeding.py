from app.db.repositories.cloud_files import is_file_uploaded, delete_file_by_id, list_uploaded_batches, is_folder_uploaded,delete_batch, delete_completed_for_batch
from app.workflow_engine.dev.file_schema import FileRef, FolderRef
from app.workflow_engine.dev.nodes.core.sink import BaseCloudSinkNode
from app.workflow_engine.dev.nodes.file.folder import BaseFolderNode
from app.workflow_engine.dev.nodes.file.file import BaseFileNode
from app.workflow_engine.core.graphs.graph_def import GraphDef
from sqlalchemy.orm import Session
from app.workflow_engine.bindings.cloud_store import ObjectStore
from app.workflow_engine.nodes.materialize import UnknownNodeTypeError
from app.workflow_engine.dev.nodes.base import BaseNode
import os
from app.workflow_engine.nodes.materialize import resolve_user_node

class SeedError(Exception):
    """A file/folder node could not be seeded — missing, expired, or wrong format.
    Detection only: the caller decides whether to collect it or abort the run."""

def seed_file_ref(db: Session, client:ObjectStore, supported: list[str],graph_id:str, node_id:str, user_id:str):
    row = is_file_uploaded(db=db, graph_id=graph_id, node_id=node_id, user_id=user_id)
    if row is None:
        raise SeedError(f"Node '{node_id}' (file input): no file has been uploaded")

    # The row says 'uploaded', but the object may have expired (2-day lifecycle
    # rule). Verify it's really there before seeding the FileRef — otherwise the
    # run starts and fails late on NoSuchKey. Clean the stale row and ask for a
    # re-upload instead.
    if client.stat(row.key) is None:
        delete_file_by_id(db, user_id=user_id, file_id=row.id)
        raise SeedError(f"Node '{node_id}' (file input): uploaded file has expired — please re-upload")

    ext = os.path.splitext(row.filename)[1].lower()
    if ext not in [fmt.lower() for fmt in supported]:
        raise SeedError(
            f"Node '{node_id}' (file input): '{row.filename}' has unsupported "
            f"extension '{ext or '(none)'}' (allowed: {supported})"
        )

    file_ref = FileRef(
        id=row.id,
        bucket=row.bucket,
        key=row.key,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
    )
    return file_ref.model_dump()


def try_delete(client: ObjectStore, key):
    try:
        client.delete(key)
    except Exception: # ClientError
        pass

def seed_folder_ref(db: Session, client:ObjectStore, supported: list[str],graph_id:str, node_id:str, user_id: str):
    batch_ids = list_uploaded_batches(db, user_id=user_id, node_id=node_id, graph_id=graph_id)
    if not batch_ids:
        raise SeedError(f"Node '{node_id}' (file input): no folder has been uploaded")
    
    for batch_id in batch_ids:
        rows = is_folder_uploaded(db, user_id=user_id, node_id=node_id, graph_id=graph_id, batch_id=batch_id)

        # any object gone → whole folder unusable: drop this batch, try older
        if any(client.stat(row.key) is None for row in rows):
            for key in delete_batch(db, user_id=user_id, node_id=node_id, graph_id=graph_id, batch_id=batch_id):
                try_delete(client, key)
            continue

        bad = [
            row.filename
            for row in rows
            if os.path.splitext(row.filename)[1].lower() not in [fmt.lower() for fmt in supported]
        ]
        if bad:
            raise SeedError(
                f"Node '{node_id}' (file input): unsupported file(s) {bad} (allowed: {supported})"
            )

        folder = FolderRef(items=[
            FileRef(
                id=row.id,
                bucket=row.bucket,
                key=row.key,
                filename=row.filename,
                content_type=row.content_type,
                size_bytes=row.size_bytes,
            )
            for row in rows
        ])
        # this batch is the current folder: drop every other batch for the node

        for key in delete_completed_for_batch(db, user_id=user_id, graph_id=graph_id, node_id=node_id, exclude_batch_id=batch_id):
            try_delete(client, key)
        return folder.model_dump()

    raise SeedError(f"Node '{node_id}' (file input): all uploaded files have expired — please re-upload")


def seed_graph(db: Session, client:ObjectStore, graph_def: GraphDef, graph_id:str, user_id: str, nodes_dict: dict[str, type[BaseNode]], warning:bool = False) -> list[str] | None:
    errors: list[str] = []
    for node_id, node_def in graph_def.nodes.items():
        cls = resolve_user_node(node_def.type, nodes_dict)

        # Cloud sink: dest_prefix is server-seeded and never fails — handle and move on.
        # Merge (don't replace) so any user config survives — e.g. the file sink's
        # `format`; only dest_prefix is server-controlled.
        if issubclass(cls, BaseCloudSinkNode):
            if not warning:
                node_def.update_config({**node_def.config, "dest_prefix": f"outputs/{graph_id}/{node_id}/"})
            continue

        if not issubclass(cls, BaseFileNode):
            continue  # ordinary node — nothing to seed

        # BaseFolderNode subclasses BaseFileNode, so test folder first.
        seed_fn = seed_folder_ref if issubclass(cls, BaseFolderNode) else seed_file_ref
        try:
            seed = seed_fn(db, client, cls.supported_formats, graph_id, node_id, user_id)
            if not warning:
                node_def.update_config(seed)
        except SeedError as e:
            if warning:
                errors.append(str(e))
            else:
                raise

    return errors if warning else None
