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

    def stat(self, key: str) -> dict | None:
        """HeadObject the key. Returns verified {size_bytes, etag}, or None if
        the object isn't actually there (upload never finished)."""
        try:
            resp = self.client.head_object(Bucket=settings.s3_bucket, Key=key)
        except ClientError:
            return None
        return {"size_bytes": resp["ContentLength"], "etag": resp["ETag"].strip('"')}

    def delete(self, key: str) -> None:
        """Delete an object. Idempotent — no error if the key is already gone."""
        self.client.delete_object(Bucket=settings.s3_bucket, Key=key)


_store: ObjectStore | None = None


def get_object_store() -> ObjectStore:
    """FastAPI dependency — one boto3 client reused across requests."""
    global _store
    if _store is None:
        _store = ObjectStore()
    return _store
