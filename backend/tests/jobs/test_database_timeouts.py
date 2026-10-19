import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_database_timeout_defaults(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_STATEMENT_TIMEOUT_MS", raising=False)
    monkeypatch.delenv("DATABASE_LOCK_TIMEOUT_MS", raising=False)
    settings = Settings(_env_file=None)
    assert settings.database_statement_timeout_ms == 30_000
    assert settings.database_lock_timeout_ms == 5_000


def test_database_timeouts_can_be_configured_from_environment(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_STATEMENT_TIMEOUT_MS", "45000")
    monkeypatch.setenv("DATABASE_LOCK_TIMEOUT_MS", "2000")
    settings = Settings(_env_file=None)
    assert settings.database_statement_timeout_ms == 45_000
    assert settings.database_lock_timeout_ms == 2_000


@pytest.mark.parametrize("field", [
    "database_statement_timeout_ms", "database_lock_timeout_ms",
])
@pytest.mark.parametrize("value", [
    0, -1, 0.5, float("inf"), float("nan"), 2_147_483_648, "invalid",
])
def test_invalid_database_timeouts_are_rejected(field, value) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value}, _env_file=None)


@pytest.mark.parametrize("value", [1, 2_147_483_647])
def test_database_timeouts_accept_postgresql_millisecond_bounds(value) -> None:
    settings = Settings(database_statement_timeout_ms=value,
                        database_lock_timeout_ms=value, _env_file=None)
    assert settings.database_statement_timeout_ms == value
    assert settings.database_lock_timeout_ms == value
