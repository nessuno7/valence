from typing import Literal, Any, get_args, Annotated, Union
from pydantic import BaseModel, Field

from ..schemas.registry import register_schema


method_literal = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
body_type_literal = Literal["json", "form", "multipart", "raw", "none"]
auth_literal = Literal["bearer", "basic", "api_key", "digest", "oauth2", "oauth2_authcode"]
location_literal = Literal["header", "query", "cookie"]


@register_schema("HttpRequestInput")
class HttpRequestInput(BaseModel):
    method: method_literal = "GET"
    url: str
    headers: dict[str, str] = {}
    query_params: dict[str, str] = {}
    body: Any = None
    body_type: body_type_literal = "none"
    auth: auth_literal | None  # the type will be a list of auth types
    timeout: float = 30.0
    follow_redirects: bool = True


QUERY_METHODS = get_args(method_literal)
BODY_TYPES = get_args(body_type_literal)
AUTH_TYPES = get_args(auth_literal)
LOCATION_TYPES = get_args(location_literal)

# Single source of truth for which AuthConfig field is the secret, per auth type.
# The repo layer (repositories/resources/http_auth.py) encrypts this field before it
# touches the row and decrypts it only in the resolver-only read path.
# Values are tuples so a type can have >1 encrypted field (oauth2_authcode carries a
# client secret AND the user's access/refresh tokens). The repo loops over these,
# skipping any that are None (tokens are absent until the user completes the login).
SECRET_FIELD = {
    "bearer": ("token",),
    "basic": ("password",),
    "api_key": ("key",),
    "digest": ("password",),
    "oauth2": ("client_secret",),
    "oauth2_authcode": ("client_secret", "access_token", "refresh_token"),
}


@register_schema("HttpRequestOutput")
class HttpRequestOutput(BaseModel):
    status_code: int
    headers: dict[str, str]
    body: Any  # dict if JSON, str otherwise
    ok: bool


class BearerAuth(BaseModel):
    type: Literal["bearer"] = "bearer"
    token: str  # encrypted at rest by the repo layer (see SECRET_FIELD)


class BasicAuth(BaseModel):
    type: Literal["basic"] = "basic"
    username: str
    password: str  # encrypted at rest by the repo layer (see SECRET_FIELD)


class ApiKeyAuth(BaseModel):
    type: Literal["api_key"] = "api_key"
    key: str  # encrypted at rest by the repo layer (see SECRET_FIELD)
    name: str = "X-API-Key"
    location: location_literal = "header"


class DigestAuth(BaseModel):
    type: Literal["digest"] = "digest"
    username: str
    password: str  # encrypted at rest by the repo layer (see SECRET_FIELD)


class OAuth2Auth(BaseModel):
    type: Literal["oauth2"] = "oauth2"
    token_url: str
    client_id: str
    client_secret: str  # the secret (see SECRET_FIELD)
    scope: str = "read:data"

class OAuth2LoginAuth(BaseModel):
    """OAuth2 authorization-code ("log in with…") flow. Unlike OAuth2Auth (machine
    client-credentials), this carries a user's tokens obtained through a browser login.

    Static fields are entered when the binding is created; the token fields are filled
    by the callback and rewritten on refresh; state/code_verifier hold the in-flight
    PKCE+CSRF login and are cleared once the callback lands. client_secret + the two
    tokens are encrypted at rest (see SECRET_FIELD)."""
    type: Literal["oauth2_authcode"] = "oauth2_authcode"
    # static — entered at creation
    authorization_url: str
    token_url: str
    client_id: str
    client_secret: str            # secret (see SECRET_FIELD)
    scope: str = ""
    # tokens — None until the user logs in; rewritten on refresh (see SECRET_FIELD)
    access_token: str | None = None
    refresh_token: str | None = None
    expires_at: float | None = None   # epoch seconds; None ⇒ never treat as expired
    # in-flight login (PKCE verifier + CSRF state); cleared after the callback
    state: str | None = None
    code_verifier: str | None = None


AuthConfig = Annotated[
    Union[BearerAuth, BasicAuth, ApiKeyAuth, DigestAuth, OAuth2Auth, OAuth2LoginAuth],
    Field(discriminator="type"),
]
