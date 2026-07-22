"""CRUD for the cloud-service (S3) credential store.

Every row is user-scoped. The plaintext secret access key is encrypted on write
(core.security) and is NEVER returned by the ordinary read paths — only
`get_cloud_secret`, used by the runtime binding resolver, decrypts it.

Mirrors db_connections.py — the two credential tables are deliberately parallel.
"""
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ...models import CloudService
from ....core.security import encrypt, decrypt


def save_cloud_service(
    db: Session,
    *,
    user_id: str,
    name: str,
    aws_access_key_id: str,
    aws_secret_access_key: str,              # plaintext in; encrypted before it touches the row
    bucket: str,                             # target bucket the resolved store is bound to
    endpoint_url: str | None = None,         # None -> real AWS
    region_name: str | None = None,          # None -> boto3 default
    public_endpoint_url: str | None = None,
) -> CloudService:
    row = CloudService(
        id=str(uuid.uuid4()),
        user_id=user_id,
        name=name,
        aws_access_key_id=aws_access_key_id,
        bucket=bucket,
        endpoint_url=endpoint_url,
        region_name=region_name,
        public_endpoint_url = public_endpoint_url,
        aws_secret_access_key_encrypted=encrypt(aws_secret_access_key),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def get_cloud_service(db: Session, *, id: str, user_id: str) -> CloudService | None:
    return db.execute(
        select(CloudService).filter_by(id=id, user_id=user_id)
    ).scalar_one_or_none()


def list_cloud_services(db: Session, *, user_id: str) -> list[CloudService]:
    return db.execute(
        select(CloudService).filter_by(user_id=user_id)
    ).scalars().all()


def delete_cloud_service(db: Session, *, id: str, user_id: str) -> bool:
    row = get_cloud_service(db, id=id, user_id=user_id)
    if row is None:
        return False
    db.delete(row)
    db.commit()
    return True


def get_cloud_secret(db: Session, *, id: str, user_id: str) -> str | None:
    """Decrypt-on-read of the stored secret access key. FOR THE RUNTIME BINDING
    RESOLVER ONLY — never call this from an API read path, or the secret leaks
    into a response. Returns None when the row doesn't exist / isn't the user's."""
    row = get_cloud_service(db, id=id, user_id=user_id)
    if row is None:
        return None
    return decrypt(row.aws_secret_access_key_encrypted)
