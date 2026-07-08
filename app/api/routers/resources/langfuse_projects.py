from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import MOCK_USER_ID
from app.db.session import get_db
from app.db.repositories.resources import langfuse_projects as repo


class LangProjCreate(BaseModel):
    # What the client sends. PLAINTEXT secret + OpenRouter key — encryption happens
    # server-side (repo.save_langproj_conn); the client never encrypts, and the
    # ciphertext is never accepted from outside.
    name: str
    public_key: str
    secret_key: str          # plaintext in; encrypted before it touches the row
    host: str
    open_router_key: str     # plaintext in; encrypted before it touches the row


class LangProjRead(BaseModel):
    # What we return. Deliberately NO keys so neither secret can leak through a
    # response even though the ORM row carries them. `id` is required by the client
    # to build the ResourceRef and to delete.
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    host: str


router = APIRouter(prefix="/langfuse-projects", tags=["langfuse-projects"])


@router.post("", response_model=LangProjRead)   # register a new Langfuse project
def create(body: LangProjCreate, db: Session = Depends(get_db)):
    return repo.save_langproj_conn(db, user_id=MOCK_USER_ID, **body.model_dump())


@router.get("", response_model=list[LangProjRead])   # dropdown list — metadata only, NO keys
def list_(db: Session = Depends(get_db)):
    return repo.list_langproj_conns(db, user_id=MOCK_USER_ID)


@router.delete("/{proj_id}")
def delete(proj_id: str, db: Session = Depends(get_db)):
    if not repo.delete_langproj_conn(db, id=proj_id, user_id=MOCK_USER_ID):
        raise HTTPException(404, "Langfuse project not found")
    return {"deleted": proj_id}
