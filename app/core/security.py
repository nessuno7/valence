# Authentication and authorisation utilities
#
# Add here when replacing MOCK_USER_ID with real auth:
#
# get_current_user(token: str = Depends(oauth2_scheme)) -> User:
#     # verifies JWT, returns the authenticated user,
#     # used as Depends(get_current_user) in every router that needs auth
#     # replaces MOCK_USER_ID in api/deps.py
#
# verify_token(token: str) -> dict:
#     # decodes and validates a JWT using the secret from settings,
#     # raises AuthorizationError on invalid/expired tokens
#
# Settings fields to add in core/config.py:
#     secret_key: str
#     algorithm: str = "HS256"
#     access_token_expire_minutes: int = 30

import hashlib
import hmac
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet

from .config import settings


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    # One Fernet, built lazily from the configured key and reused. Fernet validates
    # the key format on construction, so a malformed credentials_encryption_key
    # fails fast the first time a secret is encrypted/decrypted.
    return Fernet(settings.credentials_encryption_key)


def encrypt(plaintext: str) -> str:
    """Encrypt a binding secret (e.g. a DB password) for storage in the credential
    store. Returns a urlsafe token string; `decrypt` reverses it. The plaintext
    never touches the DB — only the token does."""
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    """Reverse `encrypt`. Raises cryptography.fernet.InvalidToken if the token was
    tampered with or was encrypted under a different key (e.g. after key rotation)."""
    return _fernet().decrypt(token.encode()).decode()


def generate_webhook_secret() -> str:
    """Fresh per-graph webhook secret. Handed to the caller once at graph creation;
    only its encrypted form is persisted (see graphs.save_graph)."""
    return secrets.token_urlsafe(32)


def verify_webhook_signature(secret: str, raw_body: bytes, signature_header: str | None) -> bool:
    """True iff `signature_header` is `sha256=<hex>` of HMAC-SHA256(secret, raw_body).
    Compared in constant time — a plain `==` leaks how many leading bytes matched."""
    if not signature_header:
        return False
    expected = "sha256=" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header)
