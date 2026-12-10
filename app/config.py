"""Centralized application configuration loaded from environment variables."""

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings validated via Pydantic."""

    app_name: str = "Webhook Delivery System"
    app_env: str = "development"
    debug: bool = False
    log_level: str = "INFO"

    database_url: str
    test_database_url: str | None = None
    secret_encryption_key: str
    admin_api_key: str

    # Celery / Redis configuration
    celery_broker_url: str = "redis://localhost:6379/0"
    celery_result_backend: str = "redis://localhost:6379/1"

    # Retry & dispatcher configuration
    max_delivery_attempts: int = Field(default=5, gt=0)
    retry_base_delay_seconds: int = Field(default=10, gt=0)
    retry_backoff_multiplier: int = Field(default=3, gt=0)
    max_retry_delay_seconds: int = Field(default=3600, gt=0)
    dispatcher_interval_seconds: int = Field(default=5, gt=0)
    dispatcher_batch_size: int = Field(default=50, gt=0)
    processing_lease_seconds: int = Field(default=60, gt=0)

    # HTTPX outbound delivery configuration
    http_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    http_read_timeout_seconds: float = Field(default=10.0, gt=0)
    http_write_timeout_seconds: float = Field(default=10.0, gt=0)
    http_pool_timeout_seconds: float = Field(default=5.0, gt=0)
    max_response_body_bytes: int = Field(default=4096, gt=0)

    # Explicit development/test-only override; must stay False in production
    allow_private_webhook_targets: bool = False

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
