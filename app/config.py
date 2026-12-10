"""Centralized application configuration loaded from environment variables."""

from functools import lru_cache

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

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
