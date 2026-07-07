# app/api/routers/resources/cloud_services.py
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import MOCK_USER_ID
from app.db.session import get_db
from app.db.repositories.resources import cloud_services as repo


class CloudServiceCreate(BaseModel):
    # What the client sends. Note: a PLAINTEXT secret key — encryption happens
    # server-side (repo.save_cloud_service); the client never encrypts, and the
    # ciphertext is never accepted from outside.
    name: str
    aws_access_key_id: str
    aws_secret_access_key: str
    bucket: str                            # target bucket the resolved store is bound to
    endpoint_url: str | None = None        # None -> real AWS
    public_endpoint_url: str | None = None
    region_name: str | None = None         # None -> boto3 default


class CloudServiceRead(BaseModel):
    # What we return. Deliberately NO secret field, so the secret cannot leak
    # through a response even though the ORM row carries it.
    model_config = ConfigDict(from_attributes=True)
    id: str
    name: str
    aws_access_key_id: str
    bucket: str
    endpoint_url: str | None
    public_endpoint_url: str | None = None
    region_name: str | None


router = APIRouter(prefix="/cloud-services", tags=["cloud-services"])


@router.post("", response_model=CloudServiceRead)   # register a new cloud service
def create(body: CloudServiceCreate, db: Session = Depends(get_db)):
    return repo.save_cloud_service(db, user_id=MOCK_USER_ID, **body.model_dump())


@router.get("", response_model=list[CloudServiceRead])   # dropdown list — metadata only, NO secret
def list_(db: Session = Depends(get_db)):
    return repo.list_cloud_services(db, user_id=MOCK_USER_ID)


@router.delete("/{service_id}")
def delete(service_id: str, db: Session = Depends(get_db)):
    if not repo.delete_cloud_service(db, id=service_id, user_id=MOCK_USER_ID):
        raise HTTPException(404, "Cloud service not found")
    return {"deleted": service_id}
