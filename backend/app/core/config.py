from functools import lru_cache
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

APP_VERSION = "0.9.0"

#: Postgres schema that holds all application tables (ADR-013). Not exposed by Supabase's
#: auto-generated REST API, so data can only be reached through FastAPI.
DB_SCHEMA = "invtrack"


class Settings(BaseSettings):
    # env_ignore_empty: "KEY=" in .env means "use the default", not an empty value.
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore", env_ignore_empty=True
    )

    app_env: Literal["development", "test", "staging", "production"] = "development"
    app_name: str = "InvTrack Industrial"
    business_timezone: str = "Asia/Karachi"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    #: "text" (readable) or "json" (one object per line, for hosted log search).
    log_format: Literal["text", "json"] = "text"

    database_url: str = Field(default="", repr=False)
    migration_database_url: str = Field(default="", repr=False)
    db_pool_size: int = 5
    db_max_overflow: int = 5
    db_connect_timeout_seconds: int = 5
    #: Alerts are re-evaluated automatically when a page opens and the last run is older.
    alert_auto_evaluate_minutes: int = 5
    #: Upper bound on rows in one CSV / PDF report export.
    report_export_max_rows: int = 10000
    #: Where product photos are kept: "local" (the media_dir folder; development and tests) or
    #: "supabase" (a private Supabase Storage bucket; required when deployed, because the disk
    #: of a hosted web service is temporary and is wiped on every deploy / restart).
    media_storage: Literal["local", "supabase"] = "local"
    #: Folder for uploaded files when media_storage=local.
    media_dir: str = "media"
    #: Supabase project URL (https://<project-ref>.supabase.co) and a SERVER-ONLY key with full
    #: access: the secret key (sb_secret_...) or the legacy service_role key. Never give this key
    #: to the browser; the web app reaches photos only through this API.
    supabase_url: str = ""
    supabase_service_role_key: str = Field(default="", repr=False)
    #: Private bucket for product photos (created by `python -m app.cli storage-setup`).
    supabase_storage_bucket: str = Field(
        default="product-media", pattern=r"^[a-z0-9][a-z0-9_.-]{2,62}$"
    )
    supabase_storage_timeout_seconds: float = Field(default=20, gt=0, le=120)
    #: Largest product photo accepted for upload (the stored copy is re-encoded and smaller).
    product_image_max_bytes: int = Field(default=5 * 1024 * 1024, ge=100_000)

    jwt_secret: str = Field(default="", repr=False)
    access_token_minutes: int = Field(default=15, ge=1, le=120)
    refresh_token_days: int = Field(default=14, ge=1, le=90)
    login_max_failed_attempts: int = Field(default=5, ge=1)
    login_lockout_minutes: int = Field(default=15, ge=1)
    password_min_length: int = Field(default=10, ge=8)
    #: Sign-in / session-refresh attempts per client address per minute (per API process).
    login_rate_limit_per_minute: int = Field(default=30, ge=1)
    refresh_rate_limit_per_minute: int = Field(default=60, ge=1)
    #: Secure flag on the refresh cookie. Defaults to True outside development/test.
    refresh_cookie_secure: bool | None = None

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @field_validator("business_timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        ZoneInfo(v)  # raises if unknown
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.business_timezone)

    @property
    def database_configured(self) -> bool:
        return bool(self.database_url)

    @property
    def auth_configured(self) -> bool:
        return len(self.jwt_secret) >= 32

    @property
    def cookie_secure(self) -> bool:
        if self.refresh_cookie_secure is not None:
            return self.refresh_cookie_secure
        return self.app_env not in ("development", "test")

    @property
    def effective_migration_url(self) -> str:
        return self.migration_database_url or self.database_url

    @property
    def is_deployed(self) -> bool:
        return self.app_env in ("staging", "production")

    def configuration_problems(self) -> list[str]:
        """Settings that are unsafe for a deployed (staging/production) environment. Messages
        name the setting, never its value."""
        problems = []
        if not self.database_configured:
            problems.append("DATABASE_URL is not set.")
        elif (
            "sslmode=require" not in self.database_url and "sslmode=verify" not in self.database_url
        ):
            problems.append("DATABASE_URL must use TLS (add ?sslmode=require or verify-full).")
        if not self.auth_configured:
            problems.append("JWT_SECRET is missing or shorter than 32 characters.")
        elif len(set(self.jwt_secret)) < 10:
            problems.append("JWT_SECRET looks like a placeholder (too few distinct characters).")
        if not self.cookie_secure:
            problems.append("REFRESH_COOKIE_SECURE must not be false outside development/test.")
        for origin in self.cors_origins:
            if origin == "*" or not origin.startswith("https://") or "localhost" in origin:
                problems.append(f"CORS_ORIGINS entry is not an https production origin: {origin}")
        if self.media_storage != "supabase":
            problems.append(
                "MEDIA_STORAGE must be supabase when deployed "
                "(a hosted service's disk is temporary)."
            )
        else:
            if not self.supabase_url.startswith("https://"):
                problems.append("SUPABASE_URL must be the https project URL.")
            if not self.supabase_service_role_key:
                problems.append("SUPABASE_SERVICE_ROLE_KEY is not set.")
        if self.log_level == "DEBUG":
            problems.append("LOG_LEVEL=DEBUG is not allowed in a deployed environment.")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
