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
    #: Comma-separated browser origins allowed to call the API with cookies.
    allowed_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    database_url: str = Field(default="postgresql+psycopg://ciq:ciq-local-only@localhost:55432/ciq")
    redis_url: str = "redis://localhost:6379/0"

    github_api_version: str = "2022-11-28"

    # GitHub App (read-only). Real values live in .env.local / secret manager;
    # never committed.
    github_app_id: int | None = None
    github_app_slug: str | None = None
    github_client_id: str = ""
    github_client_secret: str = ""
    github_private_key_path: str | None = None
    github_webhook_secret: str = ""
    github_callback_url: str = "http://localhost:8000/api/auth/github/callback"

    # Session / encryption secrets.
    session_secret: str = ""
    encryption_key: str = ""  # 32-byte Fernet key, base64-encoded
    encryption_key_version: str = "v1"  # version written to new ciphertext
    encryption_previous_key: str = ""  # retained while migrating old rows
    encryption_previous_key_version: str = "v1"

    # Session lifetimes.
    session_ttl_seconds: int = 86_400
    oauth_state_ttl_seconds: int = 600

    # Ingestion safety limits (Phase 2 uses the webhook body cap).
    max_webhook_bytes: int = 1_048_576

    # Redis/RQ workflow-ingestion dispatch.
    worker_queue_name: str = "ciq-workflow-ingestion"
    worker_max_retries: int = 5
    worker_job_timeout_seconds: int = 300
    webhook_dispatch_max_attempts: int = 5
    webhook_dispatch_retry_base_seconds: int = 5
    webhook_dispatch_retry_max_seconds: int = 300
    webhook_dispatch_lease_seconds: int = 60
    webhook_outbox_poll_interval_seconds: float = 5.0
    webhook_outbox_batch_size: int = 50

    # Cookie hardening. ``None`` means "derive from CIQ_ENV": Secure is
    # enabled automatically outside development.
    session_cookie_secure: bool | None = None

    @property
    def cookie_secure(self) -> bool:
        """Return whether session cookies must carry the ``Secure`` attribute."""

        if self.session_cookie_secure is not None:
            return self.session_cookie_secure
        return self.env.lower() not in {"development", "dev", "local", "test"}


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached settings instance."""

    return Settings()
