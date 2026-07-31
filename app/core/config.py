# core/config.py
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # searches for these variables in .env (case-insensitive)
    database_url: str
    temporal_host: str
    temporal_port: int = 7233
    mock_user_id: str = "user_dev_001"  # removed when real auth added
    # Browser origins allowed by CORS (comma-separated, no spaces needed). Add your
    # LAN IP origin (e.g. http://192.168.0.235:5173) to reach the dev API from
    # another device on the network.
    cors_allow_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # OAuth login (oauth2_authcode http_auth): api_base_url builds the redirect_uri the
    # provider calls back (must be registered with the provider); frontend_url is where
    # the callback bounces the browser after storing the tokens.
    api_base_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:5173"
    s3_endpoint_url: str
    # Browser-facing endpoint, used ONLY to sign presigned URLs. Lets the app sign
    # localhost:9000 (reachable by the browser) while its own server-side calls use
    # s3_endpoint_url (e.g. minio:9000 in Docker). Falls back to s3_endpoint_url when unset.
    s3_public_endpoint_url: str | None = None
    s3_access_key: str
    s3_secret_key: str
    s3_bucket: str
    s3_region: str
    s3_force_path_style: bool

    # ── LLM / observability ───────────────────────────────────────
    # Defaulted (not required) so the API/worker/tests still boot without LLM
    # config; the Langfuse client only fails if an LLM node actually runs with
    # these unset. LANGFUSE_HOST points at Langfuse Cloud by default.
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"
    openrouter_api_key: str = ""

    # ── Credential encryption (binding secrets: DB passwords, etc.) ──
    # Fernet key (urlsafe base64, 32 bytes) used by core/security.py to encrypt
    # connection secrets at rest in the credential store. Generate one with:
    #   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    # Required: without it a binding's secret would be stored in plaintext, which
    # is the exact thing the credential store exists to avoid.
    credentials_encryption_key: str

settings = Settings()