from typing import Literal, Any, get_args, Annotated, Union
from pydantic import BaseModel, Field, TypeAdapter
from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeDecorator

from ..schemas.registry import register_schema


method_literal = Literal["GET","POST","PUT","PATCH","DELETE","HEAD","OPTIONS"]
body_type_literal = Literal["json","form","multipart","raw","none"]
auth_literal = Literal["bearer", "basic", "api_key", "header", "query", "cookie", "digest"]
location_literal = Literal["header", "query", "cookie"]

@register_schema("HttpRequestInput")
class HttpRequestInput(BaseModel):
    method: method_literal = "GET"
    url: str
    headers: dict[str, str] = {}
    query_params: dict[str, str] = {}
    body: Any = None
    body_type: body_type_literal = "none"
    auth: auth_literal | None # the type will be a list of auth types
    timeout: float = 30.0
    follow_redirects: bool = True

QUERY_METHODS = get_args(method_literal)
BODY_TYPES = get_args(body_type_literal)
AUTH_TYPES = get_args(auth_literal)
LOCATION_TYPES = get_args(location_literal)

# Single source of truth for which AuthConfig field is the secret, per auth type.
# The repo layer (repositories/resources/http_auth.py) encrypts this field before it
# touches the row and decrypts it only in the resolver-only read path.
SECRET_FIELD = {"bearer": "token", "basic": "password",
                "api_key": "key",  "digest": "password"}

@register_schema("HttpRequestOutput")
class HttpRequestOutput(BaseModel):
    status_code: int
    headers: dict[str, str]
    body: Any          # dict if JSON, str otherwise
    ok: bool

class BearerAuth(BaseModel):
    type: Literal["bearer"] = "bearer"
    token: str          # encrypted at rest by the repo layer (see SECRET_FIELD)

class BasicAuth(BaseModel):
    type: Literal["basic"] = "basic"
    username: str
    password: str       # encrypted at rest by the repo layer (see SECRET_FIELD)

class ApiKeyAuth(BaseModel):
    type: Literal["api_key"] = "api_key"
    key: str            # encrypted at rest by the repo layer (see SECRET_FIELD)
    name: str = "X-API-Key"
    location: Literal["header", "query", "cookie"] = "header"

class DigestAuth(BaseModel):
    type: Literal["digest"] = "digest"
    username: str
    password: str       # encrypted at rest by the repo layer (see SECRET_FIELD)

AuthConfig = Annotated[
    Union[BearerAuth, BasicAuth, ApiKeyAuth, DigestAuth],
    Field(discriminator="type"),
]


_auth_adapter = TypeAdapter(AuthConfig)

class AuthConfigType(TypeDecorator):
    impl = JSON            # generic default; JSONB on postgres via load_dialect_impl
    cache_ok = True

    def load_dialect_impl(self, dialect):
        # JSONB on postgres (indexable, the prod DB); plain JSON everywhere else so the
        # SQLite test engine can compile the column too.
        impl = JSONB() if dialect.name == "postgresql" else JSON()
        return dialect.type_descriptor(impl)

    def process_bind_param(self, value, dialect):    # Python → DB
        return None if value is None else _auth_adapter.dump_python(value, mode="json")

    def process_result_value(self, value, dialect):  # DB → Python
        return None if value is None else _auth_adapter.validate_python(value)