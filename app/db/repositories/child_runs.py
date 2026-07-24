from datetime import datetime, timezone

from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from app.db.models import ChildRun


def save_child_run(
    db: Session,
    *,
    child_workflow_id: str,
    user_id: str,
    subgraph_id: str,
    root_workflow_id: str,
    parent_workflow_id: str,
    node_id: str,
    item_index: int | None = None,
) -> ChildRun:
    """Insert a child row the first time its INITIATED event is observed.
    Idempotent: if the row already exists (history replay) it is returned
    unchanged — callers backfill from a replaying stream, so this WILL be hit
    more than once per child."""
    existing = db.get(ChildRun, child_workflow_id)
    if existing is not None:
        return existing
    row = ChildRun(
        child_workflow_id=child_workflow_id,
        user_id=user_id,
        subgraph_id=subgraph_id,
        root_workflow_id=root_workflow_id,
        parent_workflow_id=parent_workflow_id,
        node_id=node_id,
        item_index=item_index,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_child_run(db: Session, *, user_id: str, child_workflow_id: str) -> ChildRun | None:
    return db.execute(
        select(ChildRun).filter_by(child_workflow_id=child_workflow_id, user_id=user_id)
    ).scalar_one_or_none()


def list_children_for_subgraph(db: Session, *, user_id: str, subgraph_id: str) -> list[ChildRun]:
    """Every recorded run of one subgraph, across all parents — the library
    'open subgraph → past runs' entry point. Most recent first."""
    return db.execute(
        select(ChildRun)
        .filter_by(user_id=user_id, subgraph_id=subgraph_id)
        .order_by(ChildRun.created_at.desc())
    ).scalars().all()


def list_children_for_parent(db: Session, *, user_id: str, parent_workflow_id: str) -> list[ChildRun]:
    """Immediate children of one run — the drill-down step. Ordered by map index
    then start time so a fan-out reads 0,1,2,..."""
    return db.execute(
        select(ChildRun)
        .filter_by(user_id=user_id, parent_workflow_id=parent_workflow_id)
        .order_by(ChildRun.item_index.asc().nulls_last(), ChildRun.created_at.asc())
    ).scalars().all()


def set_child_run_id(db: Session, *, child_workflow_id: str, run_id: str) -> ChildRun | None:
    """Backfill run_id from the STARTED event (INITIATED doesn't carry it)."""
    row = db.get(ChildRun, child_workflow_id)
    if row is None:
        return None
    row.run_id = run_id
    db.commit()
    db.refresh(row)
    return row


def set_child_status(
    db: Session,
    *,
    child_workflow_id: str,
    status: str,
    error_message: str | None = None,
) -> ChildRun | None:
    """Cache a child's terminal outcome the first time it is observed closed."""
    row = db.get(ChildRun, child_workflow_id)
    if row is None:
        return None
    row.status = status
    row.error_message = error_message
    row.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return row


def delete_child_run(db: Session, *, user_id: str, child_workflow_id: str) -> bool:
    row = get_child_run(db, user_id=user_id, child_workflow_id=child_workflow_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def delete_children_for_root(db: Session, *, user_id: str, root_workflow_id: str) -> int:
    """Drop the whole child subtree of a top-level run. Returns rows deleted."""
    deleted = db.execute(
        delete(ChildRun).filter_by(user_id=user_id, root_workflow_id=root_workflow_id)
    ).rowcount
    db.commit()
    return deleted
