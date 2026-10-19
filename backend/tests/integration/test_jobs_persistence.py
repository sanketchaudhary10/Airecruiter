from auth_helpers import authenticated_app, TEST_OWNER
import asyncio
import socket
from datetime import datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text

from app.core.config import Settings, get_settings
from app.features.jobs.parser import JDParserService
from app.features.jobs.repository import JobRepositoryError, PostgresJobRepository
from app.features.jobs.router import get_jd_parser_service, get_job_repository
from app.features.jobs.schemas import SaveJDRequest
from app.features.jobs.table import jobs, metadata
from app.integrations.ai_provider import JobAIProvider
from app.integrations.database import Database, get_database
from app.main import app


pytestmark = pytest.mark.integration


def test_api_parse_save_retrieve_with_mocked_ai(
    database: Database, monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = {
        "title": "Python Developer",
        "skillset": {"required": ["Python"], "preferred": ["FastAPI"]},
        "requirements": {
            "experience": {"min_years": 2, "max_years": 5, "text": "2-5 years"},
        },
    }
    provider.generate_linkedin_post.return_value = (
        "Hiring a Python Developer. Required: Python. "
        "Preferred: FastAPI. Experience: 2-5 years."
    )
    raw_input = {
        "raw_jd": "Python Developer. Python required; FastAPI preferred. 2-5 years.",
    }
    monkeypatch.setitem(
        app.dependency_overrides, get_jd_parser_service,
        lambda: JDParserService(provider),
    )
    monkeypatch.setitem(
        app.dependency_overrides, get_job_repository,
        lambda: PostgresJobRepository(database.sessions, TEST_OWNER),
    )
    with TestClient(authenticated_app(app)) as client:
        parsed = client.post("/ai-parser", json=raw_input)
        assert parsed.status_code == 200
        # Parsing is independent of persistence and must not write a job.
        with database.engine.connect() as connection:
            assert connection.scalar(select(func.count()).select_from(jobs)) == 0
        saved = client.post("/save-jd-db", json=parsed.json())
        assert saved.status_code == 201
        record = saved.json()
        retrieved = client.get(f"/jobs/{record['id']}")
        assert retrieved.status_code == 200
        assert retrieved.json() == record
    assert {key: record[key] for key in parsed.json()} == parsed.json()
    assert record["raw_input"]["raw_jd"] == raw_input["raw_jd"]
    assert record["job"]["company"] is None
    assert record["job"]["location"] is None
    assert record["s3_key"] is None
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 1
        assert connection.scalar(text("SHOW unix_socket_directories")) == ""
    provider.extract_job.assert_awaited_once()
    provider.generate_linkedin_post.assert_awaited_once()


@pytest.fixture
def payload() -> SaveJDRequest:
    return SaveJDRequest.model_validate({
        "job": {
            "title": "Python Developer",
            "company": "O'Reilly Test Company",
            "location": "Remote",
            "skillset": {"required": ["Python", "PostgreSQL"], "preferred": ["FastAPI"]},
            "requirements": {
                "experience": {"min_years": 2, "max_years": 5, "text": "2-5 years"},
                "qualifications": ["Relevant experience"],
                "other_requirements": ["Available for interviews"],
            },
            "metadata": {"nested": {"active": True, "values": [1, None, "\u00e9"]}},
        },
        "linkedin_post": "We're hiring Python developers.\nApply today.",
        "raw_input": {
            "raw_jd": "Hiring a Python developer.",
            "skills": ["Python"],
            "requirements": ["2-5 years"],
            "company": "O'Reilly Test Company",
            "location": "Remote",
            "additional_info": "Synthetic test data",
        },
        "s3_key": "jobs/test-artifact.json",
    })


def test_repository_round_trip_across_engines(database: Database, payload: SaveJDRequest) -> None:
    saved = asyncio.run(PostgresJobRepository(database.sessions, TEST_OWNER).save(payload))
    assert saved.created_at.utcoffset() is not None
    assert saved.model_dump(exclude={"id", "created_at"}) == payload.model_dump()
    fresh = Database(Settings(
        database_url=database.engine.url.render_as_string(hide_password=False),
        _env_file=None,
    ))
    try:
        loaded = asyncio.run(PostgresJobRepository(fresh.sessions, TEST_OWNER).get_by_id(saved.id))
        assert loaded == saved
        assert asyncio.run(PostgresJobRepository(fresh.sessions, TEST_OWNER).get_by_id(uuid4())) is None
    finally:
        fresh.dispose()


def test_api_real_save_and_retrieve(
    database: Database, payload: SaveJDRequest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", database.engine.url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    get_database.cache_clear()
    with TestClient(authenticated_app(app)) as client:
        response = client.post("/save-jd-db", json=payload.model_dump(mode="json"))
        assert response.status_code == 201
        saved = response.json()
        UUID(saved["id"])
        assert datetime.fromisoformat(saved["created_at"]).utcoffset() is not None
        assert client.get(f"/jobs/{saved['id']}").json() == saved
        assert client.get(f"/jobs/{uuid4()}").status_code == 404
        assert client.get("/jobs/invalid-id").status_code == 422
    get_database().dispose()
    get_database.cache_clear()


def test_api_validation_does_not_write(
    database: Database, payload: SaveJDRequest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", database.engine.url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    get_database.cache_clear()
    invalid = payload.model_dump(mode="json")
    invalid["job"]["requirements"]["experience"] = {"min_years": 5, "max_years": 2}
    with TestClient(authenticated_app(app)) as client:
        assert client.post("/save-jd-db", json=invalid).status_code == 422
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 0


def test_api_connection_failure_is_sanitized(
    payload: SaveJDRequest, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Reserve a loopback port without listening: never contact another database.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        port = reserved.getsockname()[1]
        monkeypatch.setenv(
            "DATABASE_URL",
            f"postgresql://job1_test:private-password@127.0.0.1:{port}/missing",
        )
        monkeypatch.setenv("DATABASE_CONNECT_TIMEOUT", "1")
        get_settings.cache_clear()
        get_database.cache_clear()
        with TestClient(authenticated_app(app)) as client:
            for response in (
                client.post("/save-jd-db", json=payload.model_dump(mode="json")),
                client.get(f"/jobs/{uuid4()}"),
            ):
                assert response.status_code == 503
                assert "private-password" not in response.text
                assert str(port) not in response.text


def test_missing_optional_fields_are_preserved(database: Database) -> None:
    request = SaveJDRequest.model_validate({
        "job": {}, "linkedin_post": "Hiring developers.",
        "raw_input": {"skills": ["Python"]},
    })
    saved = asyncio.run(PostgresJobRepository(database.sessions, TEST_OWNER).save(request))
    assert saved.job.title is None
    assert saved.job.company is None
    assert saved.job.location is None
    assert saved.s3_key is None
    assert saved.job.metadata == {}
    assert asyncio.run(PostgresJobRepository(database.sessions, TEST_OWNER).get_by_id(saved.id)) == saved


def test_failed_save_rolls_back_and_session_remains_usable(
    database: Database, payload: SaveJDRequest,
) -> None:
    repository = PostgresJobRepository(database.sessions, TEST_OWNER)
    invalid = payload.model_copy(update={"linkedin_post": "   "})
    with pytest.raises(JobRepositoryError):
        asyncio.run(repository.save(invalid))
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 0
    saved = asyncio.run(repository.save(payload))
    assert asyncio.run(repository.get_by_id(saved.id)) == saved


def test_response_validation_failure_rolls_back(
    database: Database, payload: SaveJDRequest,
) -> None:
    # Valid JSONB, but not a valid SkillSet: response validation must precede commit.
    invalid = payload.model_copy(deep=True)
    invalid.job.skillset = {"unexpected": "field"}
    with pytest.warns(UserWarning, match="Pydantic serializer warnings"), pytest.raises(JobRepositoryError):
        asyncio.run(PostgresJobRepository(database.sessions, TEST_OWNER).save(invalid))
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 0


def test_get_invalid_stored_record_reports_repository_error(
    database: Database, payload: SaveJDRequest,
) -> None:
    repository = PostgresJobRepository(database.sessions, TEST_OWNER)
    saved = asyncio.run(repository.save(payload))
    with database.engine.begin() as connection:
        connection.execute(jobs.update().where(jobs.c.id == saved.id).values(
            skillset={"unexpected": "field"}
        ))
    with pytest.raises(JobRepositoryError, match="retrieve"):
        asyncio.run(repository.get_by_id(saved.id))


def test_migration_matches_metadata_and_can_round_trip(
    database: Database, migration_config: Config,
) -> None:
    with database.engine.begin() as connection:
        context = MigrationContext.configure(connection, opts={"compare_server_default": True})
        assert compare_metadata(context, metadata) == []
        checks = inspect(connection).get_check_constraints("jobs")
        assert len(checks) == 9
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0002_jobs_owner"
        migration_config.attributes["connection"] = connection
        command.downgrade(migration_config, "base")
        assert not inspect(connection).has_table("jobs")
        command.upgrade(migration_config, "head")
        assert compare_metadata(context, metadata) == []
