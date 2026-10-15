from collections.abc import Iterator

import pytest

from app.core.config import get_settings
from app.integrations.database import get_database


@pytest.fixture(autouse=True)
def isolate_database_configuration(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Tests must never connect to the developer's .env database.
    monkeypatch.setenv("DATABASE_URL", "")
    get_database.cache_clear()
    get_settings.cache_clear()
    yield
    database = get_database()
    if database is not None:
        database.dispose()
    get_database.cache_clear()
    get_settings.cache_clear()
