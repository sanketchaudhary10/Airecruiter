from auth_helpers import authenticated_app, TEST_OWNER
import asyncio
import ast
from io import StringIO
from pathlib import Path
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, OperationalError, TimeoutError

from app.core.config import Settings
from app.features.jobs.repository import (
    JobRepositoryError,
    JobRepositoryUnavailableError,
    JobRepository,
    PostgresJobRepository,
)
from app.features.jobs.router import get_job_repository
from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest
from app.integrations.database import Database
from app.main import app


@pytest.mark.parametrize("prefix", ["postgres", "postgresql", "postgresql+psycopg"])
def test_database_url_normalized_without_connecting(prefix: str) -> None:
    settings = Settings(
        database_url=f"{prefix}://user:private-password@localhost/job1",
        _env_file=None,
    )
    database = Database(settings)
    try:
        assert database.engine.url.drivername == "postgresql+psycopg"
        assert database.engine.pool.checkedout() == 0
        assert "private-password" not in repr(settings)
    finally:
        database.dispose()


@pytest.mark.parametrize(
    "url", ["sqlite:///jobs.db", "postgresql://localhost", "not-a-url"]
)
def test_invalid_database_configuration(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(database_url=url, _env_file=None)


def test_unconfigured_database() -> None:
    settings = Settings(database_url="  ", _env_file=None)
    assert settings.database_url is None
    with pytest.raises(ValueError, match="DATABASE_URL is required"):
        Database(settings)


@pytest.mark.parametrize(
    "field,value",
    [
        ("database_pool_size", 0),
        ("database_max_overflow", -1),
        ("database_pool_timeout", 0),
        ("database_connect_timeout", 0),
        ("database_pool_timeout", float("inf")),
        ("database_pool_timeout", float("nan")),
    ],
)
def test_invalid_pool_configuration(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value}, _env_file=None)


@pytest.mark.parametrize(
    "error,expected",
    [
        (OperationalError("private SQL", {}, Exception("private credentials")),
         JobRepositoryUnavailableError),
        (TimeoutError("private diagnostics"), JobRepositoryUnavailableError),
        (IntegrityError("private SQL", {}, Exception("private constraints")),
         JobRepositoryError),
    ],
)
@pytest.mark.parametrize("operation", ["save", "get"])
def test_repository_translates_database_errors(
    error: Exception, expected: type[Exception], operation: str
) -> None:
    sessions = MagicMock(side_effect=error)
    repository = PostgresJobRepository(sessions, TEST_OWNER)
    request = SaveJDRequest.model_validate({
        "job": {},
        "linkedin_post": "Hiring developers.",
        "raw_input": {"skills": ["Python"]},
    })
    call = repository.save(request) if operation == "save" else repository.get_by_id(uuid4())
    with pytest.raises(expected) as raised:
        asyncio.run(call)
    assert "private" not in str(raised.value)
    assert raised.value.__cause__ is error


def test_get_without_configured_database() -> None:
    with TestClient(authenticated_app(app)) as client:
        response = client.get(f"/jobs/{uuid4()}")
        assert response.status_code == 503
        assert client.get("/jobs/not-a-uuid").status_code == 422


@pytest.mark.parametrize(
    "error,expected_status",
    [(JobRepositoryUnavailableError("private credentials"), 503),
     (JobRepositoryError("private SQL"), 500)],
)
def test_get_repository_failures(
    monkeypatch: pytest.MonkeyPatch, error: Exception, expected_status: int,
) -> None:
    repository = AsyncMock(spec=JobRepository)
    repository.get_by_id.side_effect = error
    monkeypatch.setitem(app.dependency_overrides, get_job_repository, lambda: repository)
    with TestClient(authenticated_app(app)) as client:
        response = client.get(f"/jobs/{uuid4()}")
    assert response.status_code == expected_status
    assert "private" not in response.text


def test_get_success_and_missing_job(monkeypatch: pytest.MonkeyPatch) -> None:
    repository = AsyncMock(spec=JobRepository)
    saved = SavedJobResponse(
        job={}, linkedin_post="Hiring developers.", raw_input={"skills": ["Python"]},
        id=uuid4(), created_at=datetime.now(UTC),
    )
    repository.get_by_id.return_value = saved
    monkeypatch.setitem(app.dependency_overrides, get_job_repository, lambda: repository)
    with TestClient(authenticated_app(app)) as client:
        response = client.get(f"/jobs/{saved.id}")
        assert response.status_code == 200
        assert response.json() == saved.model_dump(mode="json")
        repository.get_by_id.assert_awaited_once_with(saved.id)
        repository.get_by_id.return_value = None
        assert client.get(f"/jobs/{uuid4()}").status_code == 404


def test_baseline_migration_preserves_existing_sql() -> None:
    backend = Path(__file__).resolve().parents[2]
    revision = backend / "migrations" / "versions" / "0001_jobs.py"
    tree = ast.parse(revision.read_text(encoding="utf-8"))
    upgrade = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                   and node.name == "upgrade")
    sql = ast.literal_eval(upgrade.body[0].value.args[0])
    original = (backend / "migrations" / "001_create_jobs.sql").read_text(encoding="utf-8")
    assert sql.split() == original.split()
    output = StringIO()
    config = Config(str(backend / "alembic.ini"), output_buffer=output)
    command.upgrade(config, "head", sql=True)
    assert "CREATE TABLE jobs" in output.getvalue()
    assert "0001_jobs" in output.getvalue()
