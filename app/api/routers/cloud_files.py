import uuid

from botocore.exceptions import ClientError
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.repositories import graphs as graphs_repo
from app.db.repositories import subgraphs as subgraph_repo
from app.db.repositories import cloud_files as files_repo
from app.api.deps import MOCK_USER_ID
from app.cloud_storage.object_store import ObjectStore, get_object_store
from app.workflow_engine.schemas.file_schema import FileRef
from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.nodes.file import BaseFileNode
import os

router = APIRouter(prefix="/graphs/{graph_id}/nodes/{node_id}/files", tags=["files"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MiB

class FileUploadRequest(BaseModel):
    filename: str
    content_type: str
    size_bytes: int  # client-claimed; only used to enforce the size limit here


class PresignResponse(BaseModel):
    file_id: str
    bucket: str
    key: str
    upload_url: str


@router.post(":presign", response_model=PresignResponse, status_code=201)
def presign_upload(
    graph_id: str,
    node_id: str,
    body: FileUploadRequest,
    db: Session = Depends(get_db),
    client: ObjectStore = Depends(get_object_store),
):
    """Step 1: validate, reserve a 'pending' DB row, hand back a presigned PUT URL.
    The frontend then PUTs the bytes straight to MinIO using `upload_url`."""
    # first confirm that graph_id exists and node_id exixtx in graph_id. 
    # check for extension (pull allowed)

    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        graph_row = subgraph_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
        if graph_row is None:
            raise HTTPException(status_code=404, detail="Graph or subgraph not found")
    
    if node_id not in graph_row.nodes:
        raise HTTPException(status_code=404, detail="Node not found in graph")
    
    if not issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFileNode):
        raise HTTPException(status_code=422, detail="Node does not accept file input")

    if body.size_bytes > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds max size of {MAX_UPLOAD_BYTES} bytes")

    ext = os.path.splitext(body.filename)[1].lower()
    if  ext not in resolve(graph_row.nodes[node_id]["type"]).supported_formats:
        raise HTTPException(status_code=415, detail=f"File extension {ext} is not supported")

    file_id = uuid.uuid4().hex
    key = f"uploads/{MOCK_USER_ID}/{graph_id}/{node_id}/{file_id}/{body.filename}"

    row = files_repo.save_file_req(
        db,
        file_id=file_id,
        user_id=MOCK_USER_ID,
        graph_id=graph_id,
        node_id=node_id,
        key=key,
        filename=body.filename,
        content_type=body.content_type,
        size_bytes=body.size_bytes,
    )

    old_keys = files_repo.delete_pending_for_node( # deletes all other pending filed for that node id
        db,
        user_id=MOCK_USER_ID,
        graph_id=graph_id,
        node_id=node_id,
        exclude_file_id=file_id,
    )
    for old_key in old_keys:
        try:
            client.delete(old_key)
        except ClientError:
            # swap already committed; a leftover object is just an orphan that
            # the bucket lifecycle rule will reap. Don't fail the request.
            pass

    upload_url = client.presign_put(key, body.content_type)
    return PresignResponse(file_id=row.id, bucket=row.bucket, key=row.key, upload_url=upload_url)


@router.post("/{file_id}:complete", response_model=FileRef)
def complete_upload(
    graph_id: str,
    node_id: str,
    file_id: str,
    db: Session = Depends(get_db),
    client: ObjectStore = Depends(get_object_store),
):
    """Step 2: the frontend calls this after its PUT finishes. We verify the object
    really landed in MinIO (HeadObject), then flip the row 'pending' -> 'uploaded'
    with the server-verified size/etag."""

    row = files_repo.get_file_req(db, user_id=MOCK_USER_ID, file_id=file_id, status="pending")
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    
    if graph_row is None:
        graph_row = subgraph_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
        if graph_row is None:
            raise HTTPException(status_code=404, detail="Graph or subgraph not found")
    
    if node_id not in graph_row.nodes:
        raise HTTPException(status_code=404, detail="Node not found in graph")
    
    if not issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFileNode):
        raise HTTPException(status_code=422, detail="Node does not accept file input")
    
    if row is None:
        # not found, not owned by this user, or already completed
        raise HTTPException(status_code=409, detail="No pending upload for this file")

    meta = client.stat(row.key)
    if meta is None:
        raise HTTPException(status_code=400, detail="Object not found in storage — upload did not complete")
    if meta["size_bytes"] > MAX_UPLOAD_BYTES:
        # client under-claimed at presign; the real object is too big.
        client.delete(row.key)          # don't leave an oversized orphan
        raise HTTPException(status_code=413, detail=f"File exceeds max size of {MAX_UPLOAD_BYTES} bytes")

    row = files_repo.validate_file_req(
        db,
        file_id=file_id,
        user_id=MOCK_USER_ID,
        etag=meta["etag"],
        size_bytes=meta["size_bytes"],
    )
    if row is None:
        # lost the race to a concurrent :complete — already uploaded
        raise HTTPException(status_code=409, detail="Upload already completed")

    # Replace: now that the new file is `uploaded`, drop any previously-completed
    # file for this node (DB rows committed here), then delete their objects.
    # Promote-then-delete order means the node always has >=1 usable file.
    old_keys = files_repo.delete_completed_for_node(
        db,
        user_id=MOCK_USER_ID,
        graph_id=graph_id,
        node_id=node_id,
        exclude_file_id=file_id,
    )
    for key in old_keys:
        try:
            client.delete(key)
        except ClientError:
            # swap already committed; a leftover object is just an orphan that
            # the bucket lifecycle rule will reap. Don't fail the request.
            pass

    return FileRef(
        id=row.id,
        bucket=row.bucket,
        key=row.key,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
    )


@router.get("", response_model=FileRef | None)
def get_current_file(
    graph_id: str,
    node_id: str,
    db: Session = Depends(get_db),
    client: ObjectStore = Depends(get_object_store),
):
    """Return this node's current `uploaded` file as a FileRef, or null if none.
    Lets the frontend show 'uploaded: <name>' after a reload — the FileRef isn't
    kept in node config (it's seeded server-side at run start), so the UI has to
    ask the server what's currently attached."""
    row = files_repo.is_file_uploaded(db, node_id=node_id, graph_id=graph_id, user_id=MOCK_USER_ID)
    if row is None:
        return None
    # The row says 'uploaded', but the object may have expired (2-day lifecycle
    # rule). Verify it's really there; if gone, clean the stale row and report
    # none so the UI stops showing a file that no longer exists.
    if client.stat(row.key) is None:
        files_repo.delete_file_by_id(db, user_id=MOCK_USER_ID, file_id=row.id)
        return None
    return FileRef(
        id=row.id,
        bucket=row.bucket,
        key=row.key,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
    )
