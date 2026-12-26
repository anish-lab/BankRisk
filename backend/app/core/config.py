"""Environment-driven application configuration using pydantic-settings."""

import secrets
from pathlib import Path

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def validate_database_url(value: str) -> str:
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    try:
        url = make_url(value)
    except (ArgumentError, ValueError):
        raise ValueError("Invalid DATABASE_URL") from None
    if url.get_backend_name() == "postgresql" and not (url.username and url.password):
        raise ValueError("DATABASE_URL requires explicit PostgreSQL credentials")
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
        case_sensitive=False,
    )

    app_name: str = "BankRisk API"
    app_version: str = "0.2.0"
    api_v1_prefix: str = "/api/v1"
    environment: str = "development"

    database_url: str = Field(min_length=1, repr=False)

    # Explicit JWT_SECRET_KEY is mandatory in production; dev falls back to random ephemeral key.
    jwt_secret_key: str | None = Field(default=None)
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(default=60, ge=5, le=1440)

    cookie_name: str = "bankrisk_session"
    csrf_cookie_name: str = "bankrisk_csrf"
    cookie_secure: bool = False
    cookie_samesite: str = "lax"

    cors_origins: str = "http://localhost:5173"
    upload_root: Path = Path("data/uploads")
    max_upload_bytes: int = Field(default=100 * 1024 * 1024, ge=1024)
    max_xlsx_uncompressed_bytes: int = Field(default=200 * 1024 * 1024, ge=1024)
    max_xlsx_entries: int = Field(default=2000, ge=10)
    allow_open_registration: bool | None = None
    login_rate_limit_attempts: int = Field(default=10, ge=1)
    login_rate_limit_window_seconds: int = Field(default=300, ge=1)
    log_level: str = "INFO"

    _database_credentials = field_validator("database_url")(validate_database_url)

    @model_validator(mode="after")
    def validate_security_settings(self):
        is_prod = self.environment.strip().lower() == "production"
        if self.allow_open_registration is None:
            object.__setattr__(self, "allow_open_registration", not is_prod)
        if self.jwt_algorithm != "HS256":
            raise ValueError("JWT_ALGORITHM must be HS256")
        if self.jwt_secret_key is not None and len(self.jwt_secret_key) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters")
        if is_prod:
            if not self.jwt_secret_key:
                raise ValueError("JWT_SECRET_KEY must be explicitly set in production")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
            if any(o == "*" for o in self.cors_origin_list):
                raise ValueError("Wildcard CORS origins are forbidden in production")
        elif self.jwt_secret_key is None:
            object.__setattr__(self, "jwt_secret_key", secrets.token_urlsafe(32))
        if self.cookie_samesite.lower() not in ("lax", "strict", "none"):
            raise ValueError("COOKIE_SAMESITE must be lax, strict or none")
        if self.cookie_samesite.lower() == "none" and not self.cookie_secure:
            raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]
