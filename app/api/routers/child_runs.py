# Browse/inspect child workflow runs (subgraphRef fan-in, map fan-out) recorded
# per parent run. Rows are populated by the logs backfill, not created here; this
# router only reads/deletes. Every query is scoped by user_id, so a user only
# ever sees their own child rows.
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.db.repositories import child_runs
from app.db.repositories import subgraphs as subgraphs_repo
from app.api.deps import MOCK_USER_ID

router = APIRouter(prefix="/child-runs", tags=["child-runs"])


# --- static segments first: keep them from matching /{child_workflow_id} ---

@router.get("/subgraph/{subgraph_id}")
def list_runs_for_subgraph(subgraph_id: str, db: Session = Depends(get_db)):
    """Every recorded run of a subgraph, across all parents — the 'open subgraph
    → past runs' library view."""
    if subgraphs_repo.get_graph(db, user_id=MOCK_USER_ID, graph_id=subgraph_id) is None:
        raise HTTPException(status_code=404, detail="Subgraph not found")
    return child_runs.list_children_for_subgraph(db, user_id=MOCK_USER_ID, subgraph_id=subgraph_id)


@router.get("/parent/{parent_workflow_id}")
def list_children(parent_workflow_id: str, db: Session = Depends(get_db)):
    """Immediate children of a run (root run or a nested child) — one drill-down
    level. Not 404-guarded on the parent: a run with no children legitimately
    returns []."""
    return child_runs.list_children_for_parent(db, user_id=MOCK_USER_ID, parent_workflow_id=parent_workflow_id)


@router.delete("/root/{root_workflow_id}")
def delete_subtree(root_workflow_id: str, db: Session = Depends(get_db)):
    deleted = child_runs.delete_children_for_root(db, user_id=MOCK_USER_ID, root_workflow_id=root_workflow_id)
    return {"deleted": deleted}


@router.get("/{child_workflow_id}")
def get_child(child_workflow_id: str, db: Session = Depends(get_db)):
    row = child_runs.get_child_run(db, user_id=MOCK_USER_ID, child_workflow_id=child_workflow_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Child run not found")
    return row


@router.delete("/{child_workflow_id}")
def delete_child(child_workflow_id: str, db: Session = Depends(get_db)):
    if not child_runs.delete_child_run(db, user_id=MOCK_USER_ID, child_workflow_id=child_workflow_id):
        raise HTTPException(status_code=404, detail="Child run not found")
    return {"deleted": 1}
