from sqlalchemy import func, select, update, delete
from sqlalchemy.orm import Session
from app.db.models import CloudFile

"""
function needed (only working with the refernces):
save file ref
get file ref
"""

def save_file_req(
    db: Session,
    *,
    file_id: str,
    user_id: str,
    graph_id: str,
    node_id: str,
    key: str,
    filename: str,
    content_type: str,
    size_bytes: int,
    batch_id: str | None,
    bucket: str,
) -> CloudFile:
    row = CloudFile(
        id = file_id,
        user_id     = user_id,
        graph_id    = graph_id,
        node_id     = node_id,
        # status      = default= "pending"
        bucket      = bucket,   # the graph's store bucket (default or the user's), not the column default
        key         = key,
        filename    = filename,
        content_type = content_type,
        size_bytes  = size_bytes, # at this point size is the client-claimed value; replaced on :complete
        etag        = None,
        uploaded_at = None, # set to func.now() on :complete
        batch_id = batch_id
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_file_req(db: Session, *, user_id: str, file_id: str, status: str) -> CloudFile | None:
    return db.execute(
        select(CloudFile)
        .filter_by(id=file_id, user_id=user_id, status=status)  # filter by user to avoid leaking files to other users?
    ).scalar_one_or_none()

def get_file_reqs(db: Session, *, user_id: str, batch_id: str, status: str) -> list[CloudFile] | None:
    return db.execute(
        select(CloudFile)
        .filter_by(batch_id=batch_id, user_id=user_id, status=status)
    ).scalars().all()  # does not use scalar_one_or_none() so return whole list

def is_file_uploaded(db: Session, *, node_id: str, graph_id: str, user_id: str) -> CloudFile | None:
    return db.execute(
        select(CloudFile)
        .filter_by(node_id=node_id, user_id=user_id, graph_id=graph_id, status="uploaded")  # filter by user to avoid leaking files to other users?
    ).scalars().first()  # may transiently match >1 uploaded row; take the first as before

def is_folder_uploaded(db: Session, *, node_id: str, graph_id: str, user_id: str, batch_id:str) -> list[CloudFile] | None:
    return db.execute(
        select(CloudFile)
        .filter_by(node_id=node_id, user_id=user_id, graph_id=graph_id, batch_id=batch_id, status="uploaded")  # filter by user to avoid leaking files to other users?
    ).scalars().all()  # list[0] return the last upload element

def list_uploaded_batches(db: Session, *, user_id: str, graph_id: str, node_id: str) -> list[str]:
    """Distinct `uploaded` batch ids for this node, newest first (ordered by the
    most recent uploaded_at within each batch). Lets the reader walk batches
    latest -> oldest and pick the first intact one."""
    batch_ids = db.execute(
        select(CloudFile.batch_id)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.status == "uploaded",
            CloudFile.batch_id.isnot(None),
        )
        .group_by(CloudFile.batch_id)
        .order_by(func.max(CloudFile.uploaded_at).desc())  # orders by thelast file aupload_at
    ).scalars().all()
    return list(batch_ids)


def delete_file_by_id(db: Session, *, user_id: str, file_id: str) -> None:
    """Drop a single file row (any status). Used to clean a stale `uploaded` row
    whose object has expired/vanished from storage — caught at run start or on
    panel open. Idempotent: deleting an already-gone row is a no-op."""
    db.execute(delete(CloudFile).filter_by(id=file_id, user_id=user_id))
    db.commit()


def validate_file_req(db: Session, *, file_id: str, user_id: str, etag: str, size_bytes: int) -> CloudFile | None: # validate in the Endpoint function, also check with direct clint call to MinIO
    updated = db.execute(
        update(CloudFile)
        .filter_by(id=file_id, user_id=user_id, status="pending")
        .values(
            status="uploaded",
            size_bytes=size_bytes,
            etag=etag,
            uploaded_at=func.now(),
        )
    ).rowcount  # updates return the number of rows that ahve bee changes (in theory only 1)
    db.commit()
    if updated == 0:
        return None                      # no pending row, or lost the race → endpoint 409
    return db.execute(
        select(CloudFile).filter_by(id=file_id, user_id=user_id)
    ).scalar_one_or_none()

def delete_completed_for_node(
    db: Session,
    *,
    user_id: str,
    graph_id: str,
    node_id: str,
    exclude_file_id: str,
) -> list[str]:
    """Delete every other `uploaded` row for this (user, graph, node) — i.e. the
    file(s) being replaced — keeping `exclude_file_id` (the one we just promoted).

    Returns the storage keys of the deleted rows so the caller can remove the
    objects from MinIO. The DB rows are committed here; the object deletes are
    the endpoint's job."""
    rows = db.execute(
        select(CloudFile)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.status == "uploaded",
            CloudFile.id != exclude_file_id,
        )
    ).scalars().all()
    keys = [r.key for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    return keys

def delete_batch(
    db: Session,
    *,
    user_id: str,
    graph_id: str,
    node_id: str,
    batch_id: str,
) -> list[str]:
    """Delete every row of `batch_id` for this (user, graph, node), whatever its
    status — used to roll back a folder upload whose :complete failed partway.
    Returns the storage keys so the caller can delete the objects from MinIO."""
    rows = db.execute(
        select(CloudFile)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.batch_id == batch_id,
        )
    ).scalars().all()
    keys = [r.key for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    return keys

def delete_completed_for_batch(
    db: Session,
    *,
    user_id: str,
    graph_id: str,
    node_id: str,
    exclude_batch_id: str,
) -> list[str]:
    """Delete every `uploaded` row for this (user, graph, node) belonging to a
    *different* batch than `exclude_batch_id` — the batches being replaced, keeping
    the one we just promoted.

    Returns the storage keys of the deleted rows so the caller can remove the
    objects from MinIO. The DB rows are committed here; the object deletes are
    the endpoint's job."""
    rows = db.execute(
        select(CloudFile)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.status == "uploaded",
            CloudFile.batch_id != exclude_batch_id,
        )
    ).scalars().all()
    keys = [r.key for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    return keys

def delete_pending_for_batch(
    db: Session,
    *,
    user_id: str,
    graph_id: str,
    node_id: str,
    exclude_batch_id: str, 
):
    rows = db.execute(
        select(CloudFile)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.status == "pending",
            CloudFile.batch_id != exclude_batch_id,
        )
    ).scalars().all()
    keys = [r.key for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    return keys

def delete_pending_for_node(
    db: Session,
    *,
    user_id: str,
    graph_id: str,
    node_id: str,
    exclude_file_id: str, 
):
    rows = db.execute(
        select(CloudFile)
        .filter(
            CloudFile.user_id == user_id,
            CloudFile.graph_id == graph_id,
            CloudFile.node_id == node_id,
            CloudFile.status == "pending",
            CloudFile.id != exclude_file_id,
        )
    ).scalars().all()
    keys = [r.key for r in rows]
    for r in rows:
        db.delete(r)
    db.commit()
    return keys

