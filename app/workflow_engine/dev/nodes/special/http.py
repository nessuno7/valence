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
  3. MULTI-SLOT / STATUS ROUTING — route success vs error to different output slots
     (each its own schema), like the gate.
  5. OAuth2 support
  4. SSRF — ACCEPTED as a known risk (arbitrary server-side URL fetch can reach
     169.254.169.254 / internal services). Revisit with an egress allowlist if
     tenancy tightens.
────────────────────────────────────────────────────────────────────────────────

Depends on one piece of plumbing still tracked in the plan:
  • the `http_auth` binding RESOLVER (app/workflow_engine/bindings/http_auth.py) is
    still empty — get_resources("auth") will raise until it registers
    @binding_kind("http_auth") returning an `httpx.Auth` built from
    get_http_auth_config(). Until then, only unauthenticated requests work.
"""


from ..core.processor import BaseProcessorNode
from ....nodes.registry import register_type, register_node
from ...common_contracts import v1_http_cntr
from ...http_schemas import HttpRequestOutput


# A response whose media type isn't JSON/text is treated as binary: the bytes go to
# the object store and `body` carries the FileRef instead of an inline value.
def _is_text_media(ctype: str) -> bool:
    """True when the response body is inline text (JSON/text), False when it's a
    binary blob to spill to the store. Empty content-type (HEAD/204/…) counts as
    text so those keep returning an empty string, not an empty file."""
    ct = ctype.split(";", 1)[0].strip().lower()
    return (
        not ct
        or ct.startswith("text/")
        or ct in {"application/json", "application/xml", "application/xhtml+xml",
                  "application/javascript", "application/x-www-form-urlencoded"}
        or ct.endswith("+json") or ct.endswith("+xml")
    )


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
        import httpx
        from temporalio.exceptions import ApplicationError

        inp = self.parse_inputs(inputs)["default"]        # HttpRequestInput

        # Auth comes from the http_auth binding (secrets stay out of the graph /
        # Temporal history) — NOT from the input. The resolver returns a ready
        # httpx.Auth; absent binding -> unauthenticated.
        auth = self.get_resources("auth") if "auth" in self._bindings else None

        headers = dict(inp.headers)            # copy; don't mutate the input
        params = dict(inp.query_params)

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

        async with httpx.AsyncClient(
            timeout=inp.timeout, follow_redirects=inp.follow_redirects,
        ) as client:
            resp = await client.request(
                method=inp.method, url=inp.url,
                headers=headers or None, params=params or None,
                auth=auth, **body_kwargs,
            )

        # 429 + 5xx are transient -> raise so Temporal retries. Everything else (2xx
        # and deterministic 4xx) is returned as data with `ok`, so downstream can branch
        # on it. (Drop this block to return every status, incl. 5xx, as data.)
        if resp.status_code == 429 or resp.status_code >= 500:
            resp.raise_for_status()

        # JSON / text bodies come back inline; anything else is a binary blob that we
        # spill to the object store, so `body` carries a FileRef instead of raw bytes.
        ctype = resp.headers.get("content-type", "")
        if not _is_text_media(ctype):
            parsed = self._spill_binary(resp)
        elif "json" in ctype.split(";", 1)[0].lower():
            parsed = resp.json()
        else:
            parsed = resp.text

        return self.emit("default", HttpRequestOutput(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            body=parsed,
            ok=resp.is_success,               # True for 2xx
        ))

    def _spill_binary(self, resp):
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

        media_type = resp.headers.get("content-type", "").split(";", 1)[0].strip() \
            or "application/octet-stream"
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
        from urllib.parse import unquote, urlsplit

        def _with_ext(name: str) -> str:
            # Add the media-type's extension when the name carries none (an
            # extension-less basename like `png` downloads as an unrecognised file).
            if os.path.splitext(name)[1]:
                return name
            return name + (mimetypes.guess_extension(media_type) or "")

        cd = resp.headers.get("content-disposition", "")
        for part in cd.split(";"):
            part = part.strip()
            if part.lower().startswith("filename="):
                name = unquote(part[len("filename="):].strip().strip('"'))
                if name:
                    return _with_ext(name)

        basename = urlsplit(str(resp.url)).path.rstrip("/").rsplit("/", 1)[-1]
        if basename:
            return _with_ext(basename)

        return "download" + (mimetypes.guess_extension(media_type) or ".bin")
