from datetime import datetime, timezone

from sqlalchemy import select, delete
from sqlalchemy.orm import Session
from app.db.models import WorkflowRun


def save_run(db: Session, *, workflow_id: str, user_id: str, graph_id: str) -> WorkflowRun:
    run = WorkflowRun(workflow_id=workflow_id, user_id=user_id, graph_id=graph_id)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def get_run(db: Session, *, user_id: str, workflow_id: str) -> WorkflowRun | None:
    return db.execute(
        select(WorkflowRun).filter_by(workflow_id=workflow_id, user_id=user_id)
    ).scalar_one_or_none()


def save_terminal_status(
    db: Session,
    *,
    workflow_id: str,
    status: str,
    failed_node: str | None = None,
    error_message: str | None = None,
    result: dict | None = None
) -> WorkflowRun | None:
    """Cache a run's terminal outcome. Idempotent — callers should only invoke
    this the first time a closed workflow is observed."""
    run = db.execute(
        select(WorkflowRun).filter_by(workflow_id=workflow_id)
    ).scalar_one_or_none()
    if run is None:
        return None
    run.status = status
    run.failed_node = failed_node
    run.result = result
    run.error_message = error_message
    run.finished_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(run)
    return run


def list_runs_for_graph(db: Session, *, user_id: str, graph_id: str) -> list[WorkflowRun]:
    # Most recently started first (created_at is the run's start time).
    return db.execute(
        select(WorkflowRun)
        .filter_by(user_id=user_id, graph_id=graph_id)
        .order_by(WorkflowRun.created_at.desc())
    ).scalars().all()


def list_runs_for_user(db: Session, *, user_id: str) -> list[WorkflowRun]:
    return db.execute(
        select(WorkflowRun).filter_by(user_id=user_id)
    ).scalars().all()


def delete_runs_for_graph(db: Session, *, user_id: str, graph_id: str) -> int:
    """Delete every run row for a graph. Returns the number deleted."""
    deleted = db.execute(
        delete(WorkflowRun).filter_by(user_id=user_id, graph_id=graph_id)
    ).rowcount
    db.commit()
    return deleted


def delete_run(db: Session, *, user_id: str, workflow_id: str) -> bool:
    run = get_run(db, user_id=user_id, workflow_id=workflow_id)
    if run is None:
        return False
    db.delete(run)
    db.commit()
    return True
