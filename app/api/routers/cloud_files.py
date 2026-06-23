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
from app.workflow_engine.schemas.file_schema import FileRef, FolderRef
from app.workflow_engine.nodes.registry import resolve
from app.workflow_engine.nodes.file import BaseFileNode
from app.workflow_engine.nodes.folder import BaseFolderNode
import os
import posixpath

router = APIRouter(prefix="/graphs/{graph_id}/nodes/{node_id}/files", tags=["files"])

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MiB
MAX_FOLDER_UPLOAD_BYTES = MAX_UPLOAD_BYTES *40 #1 GiB 

class FileUploadRequest(BaseModel):
    filename: str
    content_type: str
    size_bytes: int  # client-claimed; only used to enforce the size limit here

class FolderUploadRequest(BaseModel):
    files: list[FileUploadRequest]

class FilePresignResponse(BaseModel):
    file_id: str
    bucket: str
    key: str
    upload_url: str

class FolderPresignResponse(BaseModel):
    batch_id: str
    files_responses: list[FilePresignResponse]

def _safe_relpath(name: str) -> str:
    """Normalize a client-supplied path (folder uploads send webkitRelativePath)
    into a safe relative key segment. Rejects anything that would escape the
    node's upload prefix — absolute paths and `..` traversal — and collapses
    benign `./`, `//` and backslashes."""
    cleaned = name.replace("\\", "/").lstrip("/")
    norm = posixpath.normpath(cleaned)
    if norm in (".", "..") or norm.startswith("../"):
        raise HTTPException(status_code=400, detail=f"Invalid file path: {name!r}")
    return norm


def _presign_helper(body: FileUploadRequest, key:str, db: Session, client: ObjectStore, file_id, node_id, graph_id, batch_id: str | None = None) -> FilePresignResponse:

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
        batch_id = batch_id
    )

    upload_url = client.presign_put(key, body.content_type)
    return FilePresignResponse(file_id=row.id, bucket=row.bucket, key=row.key, upload_url=upload_url)

@router.post(":presign", response_model=FilePresignResponse | FolderPresignResponse, status_code=201)
def presign_upload(
    graph_id: str,
    node_id: str,
    body: FileUploadRequest | FolderUploadRequest,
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
    
    node_cls = resolve(graph_row.nodes[node_id]["type"])
    if issubclass(node_cls, BaseFolderNode):
        batch_id = uuid.uuid4().hex
        folder_size_bytes = 0 
        for file in body.files: # check individual and total size before starting upload 
            if file.size_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"File exceeds max size of {MAX_UPLOAD_BYTES} bytes")
            
            folder_size_bytes = folder_size_bytes + file.size_bytes
            if folder_size_bytes > MAX_FOLDER_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"Folder exceeds max total size of {MAX_FOLDER_UPLOAD_BYTES} bytes")
            
            ext = os.path.splitext(file.filename)[1].lower()
            if ext not in node_cls.supported_formats:
                raise HTTPException(status_code=415, detail=f"File extension {ext} is not supported")
        
        responses: list[FilePresignResponse] = []
        for file in body.files:
            file_id = uuid.uuid4().hex

            key = f"uploads/{MOCK_USER_ID}/{graph_id}/{node_id}/{batch_id}/{_safe_relpath(file.filename)}" # folder upload sends the relative path as filename
            presign_response: FilePresignResponse = _presign_helper(file, key, db=db, client=client, file_id=file_id, node_id=node_id, graph_id=graph_id, batch_id=batch_id)
            responses.append(presign_response)

        old_keys = files_repo.delete_pending_for_batch( # deletes all other pending filed for that node id, does not need batch id
            db,
            user_id=MOCK_USER_ID,
            graph_id=graph_id,
            node_id=node_id,
            exclude_batch_id=batch_id,
        )
        for old_key in old_keys:
            try:
                client.delete(old_key)
            except ClientError:
                # swap already committed; a leftover object is just an orphan that
                # the bucket lifecycle rule will reap. Don't fail the request.
                pass

        return FolderPresignResponse(batch_id=batch_id, files_responses=responses)    
    else:
        if body.size_bytes > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"File exceeds max size of {MAX_UPLOAD_BYTES} bytes")
        
        ext = os.path.splitext(body.filename)[1].lower()
        if  ext not in resolve(graph_row.nodes[node_id]["type"]).supported_formats:
            raise HTTPException(status_code=415, detail=f"File extension {ext} is not supported")

        file_id = uuid.uuid4().hex
        key = f"uploads/{MOCK_USER_ID}/{graph_id}/{node_id}/{file_id}/{_safe_relpath(body.filename)}"
        presign_response: FilePresignResponse = _presign_helper(body, key, db=db, client=client, file_id=file_id, node_id=node_id, graph_id=graph_id)
        
        old_keys = files_repo.delete_pending_for_node( # deletes all other pending filed for that node id, does not need batch id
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
        
        return presign_response # returns to frontend


def _upload_helper(meta, db, file_id) -> FileRef:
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

    return FileRef(
        id=row.id,
        bucket=row.bucket,
        key=row.key,
        filename=row.filename,
        content_type=row.content_type,
        size_bytes=row.size_bytes,
    )
    

@router.post("/{file_id}:complete", response_model=FileRef | FolderRef)
def complete_upload(
    graph_id: str,
    node_id: str,
    file_id: str, # or batch id if node is folder Node
    db: Session = Depends(get_db),
    client: ObjectStore = Depends(get_object_store),
):
    """Step 2: the frontend calls this after its PUT finishes. We verify the object
    really landed in MinIO (HeadObject), then flip the row 'pending' -> 'uploaded'
    with the server-verified size/etag."""

    # get folder req if it is folder, return a list
    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        graph_row = subgraph_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
        if graph_row is None:
            raise HTTPException(status_code=404, detail="Graph or subgraph not found")
    
    if node_id not in graph_row.nodes:
        raise HTTPException(status_code=404, detail="Node not found in graph")
    
    if not issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFileNode):
        raise HTTPException(status_code=422, detail="Node does not accept file input")
    
    if issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFolderNode):
        # TODO: filter by batch id as well
        batch_id = file_id
        rows: list = files_repo.get_file_reqs(db, user_id=MOCK_USER_ID, batch_id=batch_id, status="pending")

        if not rows:
                raise HTTPException(status_code=409, detail="No pending upload for this batch")

        folder_size = 0
        for row in rows: # rows is going to be a alist of rows
            meta = client.stat(row.key)
            if meta is None:
                raise HTTPException(status_code=400, detail="Object not found in storage — upload did not complete")
            if meta["size_bytes"] > MAX_UPLOAD_BYTES:
                # client under-claimed at presign; the real object is too big.
                client.delete(row.key)          # don't leave an oversized orphan
                raise HTTPException(status_code=413, detail=f"File exceeds max size of {MAX_UPLOAD_BYTES} bytes")
            
            folder_size = folder_size + meta["size_bytes"]
            if folder_size > MAX_FOLDER_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"Folder exceeds max total size of {MAX_FOLDER_UPLOAD_BYTES} bytes")

        l: list[FileRef] = []
        for row in rows:
            try:
                meta = client.stat(row.key)
                file_ref: FileRef = _upload_helper(meta, db, row.id) # file_id is not really the file id, when node is 
                l.append(file_ref)
            except HTTPException as e:
                #   TODO: see what to do with fold file if lost to a concurrent save
                old_keys = files_repo.delete_batch(
                    db,
                    user_id=MOCK_USER_ID,
                    graph_id=graph_id,
                    node_id=node_id,
                    batch_id=batch_id, # delete all 
                )
                for key in old_keys:
                    try:
                        client.delete(key)
                    except ClientError:
                        pass
                raise e # raise http erro after deleting half-uploaded batch

        # Replace: now that the new file is `uploaded`, drop any previously-completed
        # file for this node (DB rows committed here), then delete their objects.
        # Promote-then-delete order means the node always has >=1 usable file.
        old_keys = files_repo.delete_completed_for_batch(
            db,
            user_id=MOCK_USER_ID,
            graph_id=graph_id,
            node_id=node_id,
            exclude_batch_id=file_id,
        )
        for key in old_keys:
            try:
                client.delete(key)
            except ClientError:
                # swap already committed; a leftover object is just an orphan that
                # the bucket lifecycle rule will reap. Don't fail the request.
                pass

        return FolderRef(files=l)
    else:
        row = files_repo.get_file_req(db, user_id=MOCK_USER_ID, file_id=file_id, status="pending")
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

        return _upload_helper(meta, db, file_id)


@router.get("", response_model=FileRef | FolderRef | None)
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

    graph_row = graphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
    if graph_row is None:
        graph_row = subgraph_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=graph_id)
        if graph_row is None:
            raise HTTPException(status_code=404, detail="Graph or subgraph not found")
    
    if node_id not in graph_row.nodes:
        raise HTTPException(status_code=404, detail="Node not found in graph")
    
    if not issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFileNode):
        raise HTTPException(status_code=422, detail="Node does not accept file input")
    
    if issubclass(resolve(graph_row.nodes[node_id]["type"]), BaseFolderNode):
        # Walk batches newest-first; return the first whose objects all still exist.
        # A stale file means the batch partially expired under the lifecycle rule —
        # the whole folder is then unusable, so drop that batch and fall back to an
        # older intact one.
        batch_ids = files_repo.list_uploaded_batches(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id)

        for batch_id in batch_ids:
            rows = files_repo.is_folder_uploaded(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id, batch_id=batch_id)
            if any(client.stat(row.key) is None for row in rows):
                old_keys = files_repo.delete_batch(db, user_id=MOCK_USER_ID, node_id=node_id, graph_id=graph_id, batch_id=batch_id)
                for key in old_keys:
                    try:
                        client.delete(key)
                    except ClientError:
                        pass
                continue

            folder = FolderRef(files=[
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
            old_keys = files_repo.delete_completed_for_batch(db, user_id=MOCK_USER_ID, graph_id=graph_id, node_id=node_id, exclude_batch_id=batch_id)
            for key in old_keys:
                try:
                    client.delete(key)
                except ClientError:
                    pass
            return folder

        return None
    else:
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


