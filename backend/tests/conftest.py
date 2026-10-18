from collections.abc import Iterator

import httpx
import pytest

from app.core.config import get_settings
from app.integrations.database import get_database
from app.core.auth import get_jwks_client


@pytest.fixture(autouse=True)
def block_live_ai_http(monkeypatch: pytest.MonkeyPatch) -> None:
    async def reject_request(
        transport: httpx.AsyncHTTPTransport, request: httpx.Request,
    ) -> httpx.Response:
        raise AssertionError("Live HTTP is disabled in tests; use a mock transport.")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_request)

    def reject_jwks_request(*args, **kwargs):
        raise AssertionError("Live JWKS HTTP is disabled in tests; use mocked keys.")

    monkeypatch.setattr("urllib.request.OpenerDirector.open", reject_jwks_request)


@pytest.fixture(autouse=True)
def isolate_database_configuration(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Tests must never connect to the developer's .env database.
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SUPABASE_URL", "")
    monkeypatch.setenv("SUPABASE_JWT_AUDIENCE", "authenticated")
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", "[]")
    # Default tests must not activate paid AI through a developer's .env.
    monkeypatch.setenv("AI_PROVIDER", "unconfigured")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("AI_MODEL", "")
    monkeypatch.setenv("AI_TIMEOUT_SECONDS", "60")
    monkeypatch.setenv("AI_MAX_OUTPUT_TOKENS", "4096")
    get_database.cache_clear()
    get_settings.cache_clear()
    get_jwks_client.cache_clear()
    yield
    database = get_database()
    if database is not None:
        database.dispose()
    get_database.cache_clear()
    get_settings.cache_clear()
    get_jwks_client.cache_clear()
