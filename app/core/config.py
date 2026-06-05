# core/config.py
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # searches for these variables in .env (case-insensitive)
    database_url: str
    temporal_host: str
    mock_user_id: str = "user_dev_001"  # removed when real auth added

settings = Settings()