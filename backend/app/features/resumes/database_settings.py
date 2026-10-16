"""Resume endpoint credentials, independent of JD settings."""
from pathlib import Path
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ResumeDatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / '.env',
        extra='ignore', hide_input_in_errors=True,
    )
    resume_api_token: SecretStr | None = None
