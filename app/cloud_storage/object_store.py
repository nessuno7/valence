import boto3
from botocore.exceptions import ClientError

from ..core.config import settings


class ObjectStore:
    def __init__(self):
        # MinIO needs path-style; flip s3_force_path_style off for providers that
        # want virtual-hosted addressing (e.g. real AWS S3). R2 works with either.
        self._addressing_style = "path" if settings.s3_force_path_style else "auto"

        # Internal client — server-side calls (stat/download/delete). In Docker this
        # endpoint is the MinIO service name; on the host it's localhost.
        self.client = self._make_client(settings.s3_endpoint_url)

        # Presign client — signs URLs the *browser* must reach. When the app runs in
        # a container, the internal endpoint (minio:9000) isn't resolvable from the
        # browser, so presign with the public endpoint instead. Falls back to the
        # internal endpoint when unset (e.g. everything running on the host).
        public_endpoint = settings.s3_public_endpoint_url or settings.s3_endpoint_url
        self._presign_client = self._make_client(public_endpoint)

    def _make_client(self, endpoint_url: str):
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=boto3.session.Config(s3={"addressing_style": self._addressing_style}),
        )

    def download(self, key: str) -> bytes:
        """Fetch the whole object into memory. Fine for the current size cap;
        revisit if large files become a concern."""
        resp = self.client.get_object(Bucket=settings.s3_bucket, Key=key)
        return resp["Body"].read()
    

    def upload(self, key: str, data: bytes, content_type: str, expires: int = 3600) -> None:
        """
        Upload used by the workflow activity itself to save the intermidiate files
        synchronous so doesn't return until data is safely stored in the 'cloud server'
        """
        return self.client.put_object(
            Bucket=settings.s3_bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    def presign_put(self, key: str, content_type: str, expires: int = 3600) -> str:
        """Return a presigned URL the client PUTs the bytes to directly.

        The client MUST send the same `Content-Type` header on its PUT as the
        `content_type` baked in here, or S3/MinIO rejects it with a signature
        mismatch.
        """
        return self._presign_client.generate_presigned_url(
            "put_object",
            Params={"Bucket": settings.s3_bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires,
        )

    def presign_get(self, key: str, filename: str, expires: int = 3600) -> str:
        """Presigned GET URL the browser downloads from directly. Forces a
        download (Content-Disposition: attachment) with the original filename.
        Signed with the browser-facing endpoint, same as presign_put."""
        return self._presign_client.generate_presigned_url(
            "get_object",
            Params={
                "Bucket": settings.s3_bucket,
                "Key": key,
                "ResponseContentDisposition": f'attachment; filename="{filename}"',
            },
            ExpiresIn=expires,
        )

    def stat(self, key: str) -> dict | None:
        """HeadObject the key. Returns verified {size_bytes, etag}, or None if
        the object isn't actually there (upload never finished)."""
        try:
            resp = self.client.head_object(Bucket=settings.s3_bucket, Key=key)
        except ClientError:
            return None
        return {"size_bytes": resp["ContentLength"], "etag": resp["ETag"].strip('"')}

    def copy(self, src_key: str, dst_key: str) -> None:
        """Server-side copy within the bucket (no bytes routed through the app).
        Last-write-wins: overwrites dst_key if it already exists."""
        self.client.copy_object(
            Bucket=settings.s3_bucket,
            Key=dst_key,
            CopySource={"Bucket": settings.s3_bucket, "Key": src_key},
        )

    def delete(self, key: str) -> None:
        """Delete an object. Idempotent — no error if the key is already gone."""
        self.client.delete_object(Bucket=settings.s3_bucket, Key=key)

    def delete_prefix(self, prefix: str) -> int: # this only deletes the intermidiate files that have prefix = /run
        """Delete every object under `prefix`. Returns the count deleted.
        Idempotent: an empty prefix deletes nothing and returns 0."""
        paginator = self.client.get_paginator("list_objects_v2")
        deleted = 0
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if not keys:
                continue                      # skip empty page (also handles the empty-prefix case)
            self.client.delete_objects(
                Bucket=settings.s3_bucket,
                Delete={"Objects": keys},
            )
            deleted += len(keys)
        return deleted                               # obj["Key"]
    

_store: ObjectStore | None = None


def get_object_store() -> ObjectStore:
    """FastAPI dependency — one boto3 client reused across requests."""
    global _store
    if _store is None:
        _store = ObjectStore()
    return _store
