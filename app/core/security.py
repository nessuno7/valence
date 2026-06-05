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
