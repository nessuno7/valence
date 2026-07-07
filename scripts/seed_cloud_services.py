"""Seed a couple of S3 cloud-service credentials pointing at DISTINCT buckets on
the local MinIO — so you can manually test per-graph / per-subgraph object stores.

Each seeded entry reuses the platform MinIO endpoint + credentials but a different
bucket; the bucket is created in MinIO if it doesn't exist yet. After seeding, the
rows appear in the graph "Object store (whole graph)" picker, and running a file
graph against one lands its files in that bucket — visible side-by-side in the
MinIO console at http://localhost:9001.

Run it where the app DB, the S3_* env, and CREDENTIALS_ENCRYPTION_KEY are present:

    docker compose exec app python -m scripts.seed_cloud_services   # inside the stack
    # or, against a local .venv with the same .env loaded:
    .venv/bin/python -m scripts.seed_cloud_services

Idempotent: existing rows (matched by name) and existing buckets are left alone.
"""
import sys
from pathlib import Path

# Allow `python scripts/seed_cloud_services.py` too (put repo root on the path so
# `import app` resolves regardless of how the script is invoked).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import settings                                       # noqa: E402
from app.db.session import SessionLocal                                    # noqa: E402
from app.db.repositories.resources.cloud_services import (                 # noqa: E402
    list_cloud_services,
    save_cloud_service,
)
from app.workflow_engine.bindings.cloud_store import get_cloud_store       # noqa: E402
from app.workflow_engine.core.binding import DEFAULT_S3_ID                 # noqa: E402

USER = settings.mock_user_id

# name -> bucket. Same MinIO creds/endpoint as the platform default store; only the
# bucket differs, so each seeded store is a visibly separate namespace to test with.
SEED: dict[str, str] = {
    "MinIO — bucket A": "test-bucket-a",
    "MinIO — bucket B": "test-bucket-b",
}


def _ensure_bucket(client, bucket: str) -> None:
    from botocore.exceptions import ClientError

    try:
        client.create_bucket(Bucket=bucket)
        print(f"  created bucket: {bucket}")
    except ClientError as e:
        code = e.response["Error"]["Code"]
        if code in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            print(f"  bucket exists: {bucket}")
        else:
            raise


def main() -> None:
    # Reuse the configured default-store boto3 client (built from S3_* settings) to
    # create the buckets — no need to re-derive endpoint/credentials here.
    client = get_cloud_store(DEFAULT_S3_ID, USER).client

    with SessionLocal() as db:
        existing = {c.name for c in list_cloud_services(db, user_id=USER)}
        for name, bucket in SEED.items():
            _ensure_bucket(client, bucket)
            if name in existing:
                print(f"skip (row exists): {name}")
                continue
            row = save_cloud_service(
                db,
                user_id=USER,
                name=name,
                aws_access_key_id=settings.s3_access_key,
                aws_secret_access_key=settings.s3_secret_key,
                bucket=bucket,
                endpoint_url=settings.s3_endpoint_url,
                public_endpoint_url=settings.s3_public_endpoint_url,
                region_name=settings.s3_region,
            )
            print(f"seeded: {name} -> {bucket} (id={row.id})")


if __name__ == "__main__":
    main()
