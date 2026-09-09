"""Runtime resolver for `kind="http_auth"` bindings.

Turns a `ResourceRef` (which carries only a credential-row `id`) into a live
`httpx.Auth` for the HTTP node. This is the ONE place the decrypted secret and the
concrete auth scheme meet — everything upstream (GraphDef, Temporal event history)
carries only the `id`. `get_http_auth_config` is the only read path that decrypts.

Unlike db.py / cloud_store.py, there is **no cache** for the auth object itself: an
httpx.Auth is cheap to build, and `httpx.DigestAuth` is *stateful* across the
challenge/re-request of a single request — sharing one instance across concurrent
node runs would be wrong. A fresh build per resolve is both correct and keeps the
decrypted secret from living in a module-level dict indefinitely.

oauth2 is the one exception: the access *token* itself (not the Auth object) is
cached per auth_id in `_tokens` (see get_cached_access_token) until it's close to
expiring, so a graph that calls the same OAuth2-protected API repeatedly doesn't run
the client-credentials grant against the IdP on every single HTTP node call.

Heavy imports (httpx, the app DB session, the config getter) are lazy so importing
this module — which happens transitively inside the Temporal workflow sandbox via
`nodes/base.py` -> `bindings/__init__.py` — never drags them into that import path.
See db.py for the full rationale.
"""
import threading
import time

from sqlalchemy.orm import Session

from .registry import binding_kind, binding_exists_check
from ..core.binding import ResourceRef

# auth_id -> (access_token, expires_at monotonic seconds). Lock guards against a
# stampede of concurrent node runs all missing the cache at once and hitting the
# IdP together (same double-checked-locking shape as db.py's _engines).
_tokens: dict[str, tuple[str, float]] = {}
_tokens_lock = threading.Lock()

# Shrinks the effective TTL so a token isn't handed out right as the IdP is about to
# invalidate it (the request using it may still be in flight a moment later).
_EXPIRY_SKEW_SECONDS = 30


def _fetch_token(token_url, client_id, client_secret, scope=None):
    """POST the client-credentials grant and return the raw token response.

    httpx (not requests) is used and imported lazily so this never loads into the
    Temporal workflow sandbox import path (see module docstring)."""
    import httpx

    data = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }
    if scope:
        data["scope"] = scope
    resp = httpx.post(token_url, data=data)
    resp.raise_for_status()
    return resp.json()


def get_access_token(token_url, client_id, client_secret, scope=None):
    """Client-credentials grant: exchange client_id/secret for an access token.
    Uncached — always runs the grant. See get_cached_access_token for the cached
    version `_build_auth` actually uses."""
    return _fetch_token(token_url, client_id, client_secret, scope)["access_token"]


def get_cached_access_token(auth_id, token_url, client_id, client_secret, scope=None):
    """Like get_access_token, but reuses a cached token for `auth_id` until it's
    close to expiring instead of running the grant on every call. When the IdP
    response omits `expires_in`, the token is cached indefinitely (matches the
    naive pre-caching behavior of just reusing whatever was last fetched)."""
    now = time.monotonic()
    cached = _tokens.get(auth_id)
    if cached is not None and cached[1] > now:
        return cached[0]
    with _tokens_lock:
        cached = _tokens.get(auth_id)          # re-check inside the lock (double-checked)
        if cached is not None and cached[1] > now:
            return cached[0]
        payload = _fetch_token(token_url, client_id, client_secret, scope)
        token = payload["access_token"]
        expires_in = payload.get("expires_in")
        expires_at = now + expires_in - _EXPIRY_SKEW_SECONDS if expires_in else float("inf")
        _tokens[auth_id] = (token, expires_at)
        return token


def _build_auth(auth_id: str, user_id: str):
    """Decrypt the stored config and build the matching `httpx.Auth`.

    bearer/api_key have no httpx built-in, so they're plain
    `Callable[[Request], Request]` (httpx wraps them in FunctionAuth); basic/digest
    use httpx's own schemes.
    """
    import httpx  # lazy (see module docstring)
    from app.db.session import SessionLocal
    from app.db.repositories.resources.http_auth import get_http_auth_config

    # Read the credential row + decrypt the secret in one short-lived app-DB session.
    with SessionLocal() as db:
        cfg = get_http_auth_config(db, id=auth_id, user_id=user_id)
    if cfg is None:
        # User-scoped query -> a missing row means it doesn't exist or isn't theirs.
        # The builder validates existence up front, so this only fires if the row was
        # deleted between build and run.
        raise KeyError(f"http auth '{auth_id}' not found for this user")

    match cfg.type:
        case "basic":
            return httpx.BasicAuth(cfg.username, cfg.password)
        case "digest":
            return httpx.DigestAuth(cfg.username, cfg.password)
        case "bearer":
            token = cfg.token

            def apply(request):
                request.headers["Authorization"] = f"Bearer {token}"
                return request

            return apply
        case "api_key":
            name, key, location = cfg.name, cfg.key, cfg.location

            def apply(request):
                if location == "header":
                    request.headers[name] = key
                elif location == "query":
                    request.url = request.url.copy_merge_params({name: key})
                elif location == "cookie":
                    # Append: the request may already carry cookies from inp.headers.
                    existing = request.headers.get("Cookie")
                    request.headers["Cookie"] = (
                        f"{existing}; {name}={key}" if existing else f"{name}={key}"
                    )
                return request

            return apply
        case "oauth2":
            # Cached per auth_id so repeated resolves (e.g. one graph run calling the
            # same API many times) don't re-run the grant until the token nears expiry.
            token_url, client_id, client_secret = (
                cfg.token_url,
                cfg.client_id,
                cfg.client_secret,
            )
            token = get_cached_access_token(auth_id, token_url, client_id, client_secret, cfg.scope)

            def apply(request):
                request.headers["Authorization"] = f"Bearer {token}"
                return request

            return apply


@binding_kind("http_auth")
def resolve_http_auth(ref: ResourceRef, user_id: str):
    """ResourceRef -> live `httpx.Auth`. Registered under kind="http_auth"; the HTTP
    node reaches it through `BaseNode.get_resources("auth")` (which passes the node's
    own `user_id`)."""
    return _build_auth(ref.id, user_id)


@binding_exists_check("http_auth")
def http_auth_ref_exists(ref: ResourceRef, user_id: str, db: Session) -> bool:
    # Cheap build-time check: just confirm the credential row exists for this user.
    # Does NOT decrypt (that's the resolver's job at run time). Reuses the store's
    # user-scoped getter.
    from app.db.repositories.resources.http_auth import get_http_auth

    return get_http_auth(db, id=ref.id, user_id=user_id) is not None
