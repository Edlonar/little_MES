"""Application settings, read from environment variables prefixed with ``OPENMES_``."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPENMES_", env_file=".env", extra="ignore")

    # PostgreSQL is the only supported production database (ADR-09).
    database_url: str = "postgresql+psycopg://openmes:openmes@localhost:5432/openmes"

    # Used to sign session cookies. MUST be changed in production.
    secret_key: str = "change-me"  # noqa: S105
    session_max_age_seconds: int = 12 * 3600
    # Set to true when Open MES is served over HTTPS.
    secure_cookies: bool = False

    default_language: str = "en"
    # Extra folder scanned for ``<lang>.json`` translation files (ADR-11).
    locales_dir: Path | None = None

    # Password policy and lockout (EF-ADM-05).
    password_min_length: int = Field(default=10, ge=4)
    max_failed_logins: int = Field(default=5, ge=1)
    lockout_minutes: int = Field(default=15, ge=1)

    # Code of the site this instance runs for (one instance per site, ADR-05).
    site_code: str = "MAIN"


@lru_cache
def get_settings() -> Settings:
    return Settings()
