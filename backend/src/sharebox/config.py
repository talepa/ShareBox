"""Settings, read from environment variables or the repo-root .env file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+asyncpg://sharebox:sharebox@localhost:5432/sharebox"
    test_database_url: str = (
        "postgresql+asyncpg://sharebox:sharebox@localhost:5432/sharebox_test"
    )

    # SecretStr keeps the value out of repr() and logs.
    vault_master_key: SecretStr = Field(default=SecretStr(""))

    # "production" turns on the startup checks in `check_production` and hides the API docs.
    environment: Literal["development", "production"] = "development"

    cookie_secure: bool = False
    session_ttl_hours: int = 336

    openai_base_url: str = "https://api.openai.com"
    anthropic_base_url: str = "https://api.anthropic.com"
    google_base_url: str = "https://generativelanguage.googleapis.com"

    provider_timeout_seconds: float = 15.0

    # Public URL of the gateway, shown to guests as their base URL (Milestone 3 serves it).
    gateway_public_url: str = "http://localhost:8001"
    invite_ttl_hours: int = 168
    # Web chat keys live in the browser's memory; a reload simply gets a new one.
    web_key_ttl_hours: int = 12

    # Gateway
    gateway_upstream_timeout_seconds: float = 600.0
    # Output cap used when a request doesn't set one (it is added to the forwarded request,
    # so the worst case is always bounded).
    gateway_default_max_output: int = 4096
    # When the worst case doesn't fit the remaining budget, the output cap is lowered to fit,
    # but never below this; below it the request is refused.
    gateway_min_output: int = 512
    gateway_max_body_bytes: int = 32 * 1024 * 1024


class UnsafeConfig(Exception):
    """Raised at startup when production settings would be insecure."""


def check_production(s: Settings) -> None:
    """Refuse to start in production with development settings. Names settings, never values."""
    if s.environment != "production":
        return
    problems = []
    if not s.cookie_secure:
        problems.append("COOKIE_SECURE must be true")
    if not s.gateway_public_url.startswith("https://"):
        problems.append("GATEWAY_PUBLIC_URL must start with https://")
    for name in ("openai_base_url", "anthropic_base_url", "google_base_url"):
        if not getattr(s, name).startswith("https://"):
            problems.append(f"{name.upper()} must start with https:// (owner keys are sent there)")
    if "sharebox:sharebox@" in s.database_url:
        problems.append("DATABASE_URL uses the development password")
    if problems:
        raise UnsafeConfig("Not safe for production: " + "; ".join(problems) + ".")


@lru_cache
def get_settings() -> Settings:
    return Settings()
