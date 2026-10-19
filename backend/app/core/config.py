from functools import lru_cache
import json
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[2] / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    resume_data_dir: str = "resume_data"

    supabase_url: str | None = None
    supabase_jwt_audience: str = Field(default="authenticated", min_length=1)
    cors_allowed_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=list,
        validation_alias=AliasChoices("cors_allowed_origins", "resume_allowed_origins"),
    )

    @field_validator("supabase_url", mode="before")
    @classmethod
    def validate_supabase_url(cls, value: object) -> object:
        if value is None or value == "":
            return None
        if not isinstance(value, str):
            raise ValueError("SUPABASE_URL must be an HTTPS project URL.")
        value = value.strip().rstrip("/")
        if not value:
            return None
        url = urlsplit(value)
        if (url.scheme != "https" or not url.hostname or url.username or url.password
                or url.path or url.query or url.fragment):
            raise ValueError("SUPABASE_URL must be an HTTPS project origin.")
        return value

    @field_validator("cors_allowed_origins", mode="before")
    @classmethod
    def validate_cors_origins(cls, value: object) -> list[str]:
        if isinstance(value, str):
            value = value.strip()
            value = json.loads(value) if value.startswith("[") else value.split(",")
        if not isinstance(value, list) or any(not isinstance(origin, str) for origin in value):
            raise ValueError("CORS origins must be a list of explicit HTTP(S) origins.")
        origins = []
        for origin in value:
            origin = origin.strip()
            if not origin:
                continue
            url = urlsplit(origin)
            if (url.scheme not in {"http", "https"} or not url.hostname
                    or "*" in origin or url.username or url.password
                    or url.path or url.query or url.fragment):
                raise ValueError("Configure explicit frontend origins without paths or wildcards.")
            # Accessing port also validates malformed/non-numeric ports.
            _ = url.port
            if origin not in origins:
                origins.append(origin)
        return origins

    database_url: SecretStr | None = None
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_pool_timeout: float = Field(default=10, gt=0, allow_inf_nan=False)
    database_connect_timeout: int = Field(default=5, ge=1)
    database_statement_timeout_ms: int = Field(default=30_000, ge=1, le=2_147_483_647)
    database_lock_timeout_ms: int = Field(default=5_000, ge=1, le=2_147_483_647)

    ai_provider: Literal["unconfigured", "openai"] = "unconfigured"
    ai_model: str | None = None
    openai_api_key: SecretStr | None = None
    ai_timeout_seconds: float = Field(default=60, gt=0, allow_inf_nan=False)
    ai_max_output_tokens: int = Field(default=4096, ge=1)

    @field_validator("ai_model", mode="before")
    @classmethod
    def normalize_ai_model(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("openai_api_key")
    @classmethod
    def normalize_openai_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        key = value.get_secret_value().strip()
        if any(character.isspace() for character in key):
            raise ValueError("OPENAI_API_KEY must not contain whitespace.")
        return SecretStr(key) if key else None

    @field_validator("database_url", mode="before")
    @classmethod
    def empty_database_url(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("database_url")
    @classmethod
    def validate_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return value
        try:
            url = make_url(value.get_secret_value())
        except ArgumentError:
            raise ValueError("DATABASE_URL must be a PostgreSQL URL.") from None
        if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"}:
            raise ValueError("DATABASE_URL must use PostgreSQL with Psycopg.")
        if not url.database:
            raise ValueError("DATABASE_URL must name a database.")
        return value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
