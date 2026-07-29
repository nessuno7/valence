"""Runtime resolver for `kind="s3"` bindings.

Turns a `ResourceRef` (which carries only a credential-row `id`) into a live
`ObjectStore` for the user's target bucket — or the platform default store built
from `.env` settings when the ref is the reserved `DEFAULT_S3_ID` sentinel.

Lazy imports (see db.py for the full rationale): `boto3` and `app.core.config`
are imported inside the build/client functions, never at module top. This module
is imported for registration inside the Temporal workflow sandbox (via
nodes/base.py -> bindings/__init__.py), so keeping the top light avoids dragging
boto3 and a constructed Settings into that import path.
"""
import threading
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy.orm import Session

from .registry import binding_kind, binding_exists_check
from ..core.binding import ResourceRef, DEFAULT_S3_REF, DEFAULT_S3_ID

_stores: dict[str, object] = {}   # ref.id -> ObjectStore
_lock = threading.Lock()

# Hosts that mean "this machine" — a presign endpoint pointing at one of these is a
# placeholder for "wherever the app is reachable", so we swap in the request's host
# (see _adjust_presign_endpoint). A real endpoint (R2, AWS, a DNS-named MinIO) never
# matches these and is signed verbatim.
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "0.0.0.0", "::1"})


def _adjust_presign_endpoint(endpoint: str | None, request_host: str | None) -> str | None:
    """Return the endpoint to presign against for a given request.

    Presigned URLs are SigV4-signed over the `Host` header, so the browser must hit
    the exact host baked into the signature. A configured *local* endpoint
    (localhost:9000) only works for a browser on the same machine. When the request
    arrived on a different host (e.g. a LAN IP), re-sign against that host — keeping
    the configured scheme and port — so the URL is reachable. Non-local endpoints are
    returned unchanged, so user-supplied R2/AWS/DNS endpoints are never rewritten."""
    if endpoint is None or not request_host:
        return endpoint
    parts = urlsplit(endpoint)
    if parts.hostname not in _LOCAL_HOSTS or request_host in _LOCAL_HOSTS:
        return endpoint
    netloc = f"{request_host}:{parts.port}" if parts.port else request_host
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


    
class ObjectStore:
    def __init__(self, endpoint_url: str|None, access_key_id:str, secret_access_key:str, region_name:str|None, bucket: str, public_endpoint_url: str | None = None):
        self._bucket = bucket
        # Kept so presign clients can be rebuilt per request host (see _presign_client_for).
        self._access_key_id = access_key_id
        self._secret_access_key = secret_access_key
        self._region_name = region_name

        # Addressing style: real AWS S3 (no custom endpoint) wants virtual-hosted;
        # any custom endpoint (MinIO/R2/S3-compatible) gets path-style — MinIO
        # requires it and R2 accepts it too.
        self._addressing_style = "virtual" if endpoint_url is None else "path"

        # Internal client — server-side calls (stat/download/delete). In Docker this
        # endpoint is the MinIO service name; on the host it's localhost.
        self.client = self._make_client(endpoint_url, access_key_id, secret_access_key, region_name)

        # Presign clients — sign URLs the *browser* must reach. When the app runs in
        # a container, the internal endpoint (minio:9000) isn't resolvable from the
        # browser, so presign with the public endpoint instead. Falls back to the
        # internal endpoint when unset (e.g. everything running on the host). A local
        # public endpoint is rewritten to the request host at presign time, so clients
        # are cached per resolved endpoint rather than built once here.
        self._presign_endpoint = public_endpoint_url or endpoint_url
        self._presign_clients: dict[str | None, object] = {}
        self._presign_lock = threading.Lock()

    @property
    def bucket(self) -> str:
        return self._bucket

    def _make_client(self, endpoint_url: str|None, access_key_id:str, secret_access_key:str, region_name:str|None):
        import boto3   # lazy: keep boto3 out of the sandbox import path (see module docstring)
        return boto3.client(
            "s3",
            endpoint_url=endpoint_url,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region_name,
            config=boto3.session.Config(s3={"addressing_style": self._addressing_style}),
        )

    def download(self, key: str) -> bytes:
        """Fetch the whole object into memory. Fine for the current size cap;
        revisit if large files become a concern."""
        resp = self.client.get_object(Bucket=self._bucket, Key=key)
        return resp["Body"].read()
    

    def upload(self, key: str, data: bytes, content_type: str) -> None:
        """
        Upload used by the workflow activity itself to save the intermidiate files
        synchronous so doesn't return until data is safely stored in the 'cloud server'
        """
        return self.client.put_object(
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    def _presign_client_for(self, request_host: str | None):
        """Presign client bound to the endpoint the browser will actually reach.
        A local public endpoint is rewritten to `request_host`; anything else is used
        verbatim. Clients are cached (and built lazily) per resolved endpoint."""
        endpoint = _adjust_presign_endpoint(self._presign_endpoint, request_host)
        client = self._presign_clients.get(endpoint)
        if client is not None:
            return client
        with self._presign_lock:
            client = self._presign_clients.get(endpoint)   # re-check inside the lock
            if client is None:
                client = self._make_client(
                    endpoint, self._access_key_id, self._secret_access_key, self._region_name
                )
                self._presign_clients[endpoint] = client
            return client

    def presign_put(self, key: str, content_type: str, expires: int = 3600, request_host: str | None = None) -> str:
        """Return a presigned URL the client PUTs the bytes to directly.

        The client MUST send the same `Content-Type` header on its PUT as the
        `content_type` baked in here, or S3/MinIO rejects it with a signature
        mismatch. `request_host` re-signs a local endpoint against the host the
        browser used (see _adjust_presign_endpoint).
        """
        return self._presign_client_for(request_host).generate_presigned_url(
            "put_object",
            Params={"Bucket": self._bucket, "Key": key, "ContentType": content_type},
            ExpiresIn=expires,
        )

    def presign_get(self, key: str, filename: str, expires: int = 3600, request_host: str | None = None) -> str:
        """Presigned GET URL the browser downloads from directly. Forces a
        download (Content-Disposition: attachment) with the original filename.
        Signed with the browser-facing endpoint, same as presign_put."""
        return self._presign_client_for(request_host).generate_presigned_url(
            "get_object",
            Params={
                "Bucket": self._bucket,
                "Key": key,
                "ResponseContentDisposition": f'attachment; filename="{filename}"',
            },
            ExpiresIn=expires,
        )

    def stat(self, key: str) -> dict | None:
        """HeadObject the key. Returns verified {size_bytes, etag}, or None if
        the object isn't actually there (upload never finished)."""
        from botocore.exceptions import ClientError   # lazy (see module docstring)
        try:
            resp = self.client.head_object(Bucket=self._bucket, Key=key)
        except ClientError:
            return None
        return {"size_bytes": resp["ContentLength"], "etag": resp["ETag"].strip('"')}

    def copy(self, src_key: str, dst_key: str) -> None:
        """Server-side copy within the bucket (no bytes routed through the app).
        Last-write-wins: overwrites dst_key if it already exists."""
        self.client.copy_object(
            Bucket=self._bucket,
            Key=dst_key,
            CopySource={"Bucket": self._bucket, "Key": src_key},
        )

    def delete(self, key: str) -> None:
        """Delete an object. Idempotent — no error if the key is already gone."""
        self.client.delete_object(Bucket=self._bucket, Key=key)

    def delete_prefix(self, prefix: str) -> int:
        """Delete every object under `prefix`. Returns the count deleted.
        Refuses the empty prefix: `list_objects_v2(Prefix="")` matches the WHOLE
        bucket, so an unguarded empty prefix would wipe everything — we return 0
        instead. Idempotent for any real prefix (no error if nothing matches)."""
        if not prefix:
            return 0
        paginator = self.client.get_paginator("list_objects_v2")
        deleted = 0
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            keys = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if not keys:
                continue                      # skip empty page
            self.client.delete_objects(
                Bucket=self._bucket,
                Delete={"Objects": keys},
            )
            deleted += len(keys)
        return deleted


def get_cloud_store(cloud_id: str, user_id: str):
    """Return the cached `ObjectStore` for a user's cloud binding (or the platform
    default), building it once on first use. Safe to share across concurrent node
    activities — the underlying boto3 client is thread-safe."""
    store = _stores.get(cloud_id)
    if store is not None:
        return store
    with _lock:
        store = _stores.get(cloud_id)          # re-check inside the lock (double-checked)
        if store is None:
            store = _build_cloud_store(cloud_id, user_id)
            _stores[cloud_id] = store
        return store


def _build_cloud_store(cloud_id: str, user_id: str):
    if cloud_id == DEFAULT_S3_ID:
        from app.core.config import settings   # lazy (see module docstring)
        return ObjectStore(
            endpoint_url=settings.s3_endpoint_url,
            access_key_id=settings.s3_access_key,
            secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            public_endpoint_url=settings.s3_public_endpoint_url,
            bucket=settings.s3_bucket,
        )
    else:

        from app.db.session import SessionLocal
        from app.db.repositories.resources.cloud_services import get_cloud_service, get_cloud_secret

        # Read the credential row + decrypt the secret in one short-lived app-DB session.
        with SessionLocal() as db:
            row = get_cloud_service(db, id=cloud_id, user_id=user_id)
            if row is None:
                # Owned-by-user check is implicit (the query is user-scoped). The builder
                # validates existence up front, so this only fires if the row was deleted
                # between build and run.
                raise KeyError(f"cloud service '{cloud_id}' not found for this user")
            secret_access_key = get_cloud_secret(db, id=cloud_id, user_id=user_id)
        return ObjectStore(
            endpoint_url=row.endpoint_url,
            access_key_id=row.aws_access_key_id,
            secret_access_key=secret_access_key,
            region_name=row.region_name,
            bucket=row.bucket,
            public_endpoint_url=row.public_endpoint_url
        )


def get_graph_store(resources: dict, user_id: str):
    """Resolve the object store for a whole graph from its stored resource pool: the
    user's 'store' binding if they picked one, else the platform default. For the
    non-node contexts (input upload, file seeding, run-file cleanup, download presign)
    that can't reach BaseNode.get_resources(). `resources` maps alias -> ResourceRef,
    either raw (JSON from a DB row, values are dicts) or parsed (GraphDef/SubgraphDef,
    values are ResourceRef) — both accepted."""
    ref = resources.get(DEFAULT_S3_REF.alias)
    if ref is None:
        ref_id = DEFAULT_S3_ID
    else:
        ref_id = ref["id"] if isinstance(ref, dict) else ref.id
    return get_cloud_store(ref_id, user_id)


@binding_kind("s3")
def resolve_store(ref: ResourceRef, user_id: str):
    """ResourceRef -> live `ObjectStore`. Registered under kind="s3"; a node reaches
    it through `BaseNode.get_resources(alias)` (which passes the node's own `user_id`)."""
    return get_cloud_store(ref.id, user_id)


@binding_exists_check("s3")
def store_ref_exists(ref: ResourceRef, user_id: str, db: Session) -> bool:
    from app.db.repositories.resources.cloud_services import get_cloud_service
    return get_cloud_service(db, id=ref.id, user_id=user_id) is not None

