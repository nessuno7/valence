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
at run time by the binding resolver), and Temporal for transient-failure retries.

Modelled on the LLM node (special/llm.py): a @register_type base whose execute is
fixed (requires_code=False), driven by a fixed contract (v1_http_cntr).

────────────────────────────────────────────────────────────────────────────────
FUTURE (deliberately NOT implemented here — flagged, see ideas.txt):
  1. MULTIPART bodies — body_type="multipart" carries {field: FileRef}; resolving
     those to bytes needs a `store` binding (like the LLM node's get_resources("store")).
     Raised as unsupported for now.
  2. BINARY responses — non-text bodies -> FileRef into the object store; add a
     response size cap.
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


@register_type("Http")
class BaseHttpNode(BaseProcessorNode):
    category = "http"
    color = "#0ea5e9"
    optional_binding_kinds = {"auth": "http_auth"}   # unauthenticated requests are valid; attach auth only when needed
    requires_code = False                     # execute is fixed; no user snippet
    code_instructions = ""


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
                # inp.body would be {field: FileRef}; resolving refs to bytes needs a
                # `store` binding this node doesn't declare yet (FUTURE #1).
                raise ApplicationError(
                    "multipart bodies are not supported yet (needs a store binding to "
                    "resolve FileRefs)", non_retryable=True,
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

        # JSON when the server says so, else the text body.
        ctype = resp.headers.get("content-type", "")
        parsed = resp.json() if "application/json" in ctype else resp.text

        return self.emit("default", HttpRequestOutput(
            status_code=resp.status_code,
            headers=dict(resp.headers),
            body=parsed,
            ok=resp.is_success,               # True for 2xx
        ))
