"""Environment-driven application settings.

Only non-secret fields are defined here. Secrets are intentionally read by the
components that need them and are never included in API responses.
"""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Settings loaded from ``CIQ_*`` environment variables and optional ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="CIQ_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "CIQ"
    env: str = "development"
    public_url: str = "http://localhost:8000"
    frontend_url: str = "http://localhost:5173"

    database_url: str = Field(default="postgresql+psycopg://ciq:ciq-local-only@localhost:55432/ciq")
    redis_url: str = "redis://localhost:6379/0"

    github_api_version: str = "2022-11-28"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""

    return Settings()
