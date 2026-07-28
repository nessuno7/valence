"""Generic HTTP request node — a universal, typed connector.

One node turns the typed system into a connector for any HTTP API: it takes a fully
described request on its INPUT port (`HttpRequestInput`: method, url, headers, query
params, body + body_type) and returns the response on its OUTPUT slot
(`HttpRequestOutput`: status_code, headers, body, ok). Both shapes are validated by
the contract, so a malformed request or response fails loud instead of flowing
untyped. Because the request comes from an input, the same node type issues a
different request each run — a true connector in a chain.

It composes with what already exists: the `http_auth` binding for credentials
(secrets stay out of the graph JSON / Temporal history — resolved to an `httpx.Auth`
at run time by the binding resolver), the `store` (s3) binding for spilling binary
response bodies to the object store as a FileRef, and Temporal for transient-failure
retries.

Modelled on the LLM node (special/llm.py): a @register_type base whose execute is
fixed (requires_code=False), driven by a fixed contract (v1_http_cntr).

────────────────────────────────────────────────────────────────────────────────
FUTURE (deliberately NOT implemented here — flagged, see ideas.txt):
  1. MULTIPART bodies — body_type="multipart" carries {field: FileRef}; resolving
     those to bytes needs the `store` binding (now declared) to read each FileRef.
     Raised as unsupported for now.
  2. MULTI-SLOT / STATUS ROUTING — route success vs error to different output slots
     (each its own schema), like the gate.
  3. OAuth2 support
  4. SSRF — ACCEPTED as a known risk (arbitrary server-side URL fetch can reach
     169.254.169.254 / internal services). Revisit with an egress allowlist if
     tenancy tightens.
  5. STREAMING — the body is fully buffered before max_binary_bytes is checked, so
     the cap limits what's *stored*, not peak memory (and JSON/text bodies aren't
     capped at all). Enforcing it at the transport needs client.stream() + an
     incremental read with early abort.
────────────────────────────────────────────────────────────────────────────────
"""


from ..core.processor import BaseProcessorNode
from ....nodes.registry import register_type, register_node
from ...common_contracts import v1_http_cntr
from ...http_schemas import HttpRequestOutput


# A response whose media type isn't JSON/text is treated as binary: the bytes go to
# the object store and `body` carries the FileRef instead of an inline value.
def _is_text_media(media: str) -> bool:
    """True when the response body is inline text (JSON/text), False when it's a
    binary blob to spill to the store. `media` is the bare lowercased media type
    (no parameters). Empty (HEAD/204/…) counts as text so those keep returning an
    empty string, not an empty file."""
    return (
        not media
        or media.startswith("text/")
        or media in {"application/json", "application/xml", "application/xhtml+xml",
                     "application/javascript", "application/x-www-form-urlencoded"}
        or media.endswith("+json") or media.endswith("+xml")
    )


# One AsyncClient per event loop: connection pooling / keep-alive across node runs
# on the same worker loop, instead of a TLS handshake per request. Keyed weakly by
# loop so a client bound to a finished loop (each test's asyncio.run) is dropped
# with it rather than reused across loops, which httpx forbids.
_clients = None   # WeakKeyDictionary[loop, httpx.AsyncClient]; built lazily


def _client():
    import asyncio
    import weakref
    import httpx   # lazy: keep httpx out of the workflow-sandbox import path

    global _clients
    if _clients is None:
        _clients = weakref.WeakKeyDictionary()
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None or client.is_closed:
        client = _clients[loop] = httpx.AsyncClient()
    return client


@register_type("Http")
class BaseHttpNode(BaseProcessorNode):
    category = "http"
    color = "#0ea5e9"
    binding_kinds = {"store": "s3"}                  # spill binary response bodies here (platform-default MinIO unless overridden)
    optional_binding_kinds = {"auth": "http_auth"}   # unauthenticated requests are valid; attach auth only when needed
    requires_code = False                     # execute is fixed; no user snippet
    code_instructions = ""
    max_binary_bytes = 25 * 1024 * 1024       # response-body cap for binary spills (25 MiB)


@register_node("v1_http_node")
class v1HttpNode(BaseHttpNode):
    contract = v1_http_cntr                   # HttpRequestInput -> HttpRequestOutput
    label = "HTTP request"
    description = "Issue the HTTP request described on the input port; return the response."

    async def execute(self, inputs, configs=None):
        from temporalio.exceptions import ApplicationError

        inp = self.parse_inputs(inputs)["default"]        # HttpRequestInput

        # Auth comes from the http_auth binding (secrets stay out of the graph /
        # Temporal history) — NOT from the input. The resolver returns a ready
        # httpx.Auth; absent binding -> unauthenticated.
        auth = self.get_resources("auth") if "auth" in self._bindings else None

        # body: pick the httpx kwarg from body_type.
        body_kwargs: dict = {}
        match inp.body_type:
            case "json":
                body_kwargs["json"] = inp.body            # sets application/json
            case "form":
                body_kwargs["data"] = inp.body            # urlencoded
            case "raw":
                body_kwargs["content"] = inp.body         # str/bytes as-is
            case "multipart":
                # inp.body would be {field: FileRef}; the `store` binding is now here to
                # read them, but building the httpx `files=` kwarg from FileRefs isn't
                # wired yet (FUTURE #1).
                raise ApplicationError(
                    "multipart bodies are not supported yet (need to resolve FileRefs "
                    "into the httpx files= kwarg)", non_retryable=True,
                )
            case "none":
                pass

        resp = await _client().request(
            method=inp.method, url=inp.url,
            headers=inp.headers or None, params=inp.query_params or None,
            timeout=inp.timeout, follow_redirects=inp.follow_redirects,
            auth=auth, **body_kwargs,
        )

        # 429 + 5xx are transient -> raise so Temporal retries. Everything else (2xx
        # and deterministic 4xx) is returned as data with `ok`, so downstream can branch
        # on it. (Drop this block to return every status, incl. 5xx, as data.)
        if resp.status_code == 429 or resp.status_code >= 500:
            resp.raise_for_status()

        # JSON / text bodies come back inline; anything else is a binary blob that we
        # spill to the object store, so `body` carries a FileRef instead of raw bytes.
        media = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not _is_text_media(media):
            parsed = self._spill_binary(resp, media)
        elif media == "application/json" or media.endswith("+json"):
            parsed = resp.json()
        else:
            parsed = resp.text

        return self.emit("default", HttpRequestOutput(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            body=parsed,
            ok=resp.is_success,               # True for 2xx
        ))

    def _spill_binary(self, resp, media_type: str):
        """Upload a binary response body to the graph store and return its FileRef.
        Enforces max_binary_bytes so a huge download can't be turned into an output."""
        from uuid import uuid4
        from temporalio.exceptions import ApplicationError
        from ...file_schemas import FileRef

        data = resp.content                    # already fully read (non-streaming request)
        if len(data) > self.max_binary_bytes:
            # Deterministic size overflow — retrying the same request won't shrink it.
            raise ApplicationError(
                f"binary response is {len(data)} bytes, over the "
                f"{self.max_binary_bytes}-byte cap", non_retryable=True,
            )

        media_type = media_type or "application/octet-stream"
        filename = self._response_filename(resp, media_type)

        store = self.get_resources("store")    # graph store (platform-default MinIO unless overridden)
        key = self.file_keygen(filename)       # runs/{run_id}/{uuid}/<name>; call once per activity
        store.upload(key, data, media_type)

        return FileRef(
            id=uuid4().hex,                    # logical id; no cloud_files DB row for derived files
            key=key,
            filename=filename,
            content_type=media_type,
            size_bytes=len(data),
        )                                      # bucket defaults to settings.s3_bucket (where upload wrote)

    @staticmethod
    def _response_filename(resp, media_type: str) -> str:
        """Best-effort download name: Content-Disposition filename, else the URL path's
        basename, else a generated name — always with an extension matching the media
        type so the saved object opens as the right type (e.g. .../image/png -> png.png,
        not an extension-less `png`)."""
        import mimetypes
        import os
        from email.message import Message
        from urllib.parse import urlsplit

        def _with_ext(name: str) -> str:
            # Add the media-type's extension when the name carries none (an
            # extension-less basename like `png` downloads as an unrecognised file).
            if os.path.splitext(name)[1]:
                return name
            return name + (mimetypes.guess_extension(media_type) or "")

        # Message.get_filename handles both the quoted `filename=` form and the
        # RFC 5987 `filename*=UTF-8''...` form (incl. decoding).
        m = Message()
        m["content-disposition"] = resp.headers.get("content-disposition", "")
        name = m.get_filename()
        if name:
            return _with_ext(name)

        basename = urlsplit(str(resp.url)).path.rstrip("/").rsplit("/", 1)[-1]
        if basename:
            return _with_ext(basename)

        return "download" + (mimetypes.guess_extension(media_type) or ".bin")
