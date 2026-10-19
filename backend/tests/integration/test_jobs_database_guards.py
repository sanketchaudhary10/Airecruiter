from auth_helpers import authenticated_app, TEST_OWNER
import asyncio
from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import event, func, insert, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.features.jobs.repository import JobRepositoryError, PostgresJobRepository
from app.features.jobs.schemas import SaveJDRequest
from app.features.jobs.table import jobs, metadata
from app.integrations.database import Database, get_database
from app.main import app


pytestmark = pytest.mark.integration


@pytest.fixture
def request_data() -> SaveJDRequest:
    return SaveJDRequest.model_validate({
        "job": {"title": "Python Developer"},
        "linkedin_post": "Hiring Python developers.",
        "raw_input": {"skills": ["Python"]},
    })


@pytest.fixture
def database_client(
    database: Database, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[TestClient]:
    monkeypatch.setenv("DATABASE_URL", database.engine.url.render_as_string(hide_password=False))
    monkeypatch.setenv("DATABASE_POOL_SIZE", "1")
    monkeypatch.setenv("DATABASE_MAX_OVERFLOW", "0")
    monkeypatch.setenv("DATABASE_POOL_TIMEOUT", "0.05")
    get_settings.cache_clear()
    get_database.cache_clear()
    try:
        with TestClient(authenticated_app(app)) as client:
            yield client
    finally:
        instance = get_database()
        if instance is not None:
            instance.dispose()
        get_database.cache_clear()
        get_settings.cache_clear()


def test_concurrent_saves_have_isolated_sessions(
    database: Database, request_data: SaveJDRequest,
) -> None:
    repository = PostgresJobRepository(database.sessions, TEST_OWNER)
    requests = [request_data.model_copy(deep=True) for _ in range(6)]
    for index, request in enumerate(requests):
        request.job.title = f"Python Developer {index}"

    async def save_and_load() -> None:
        saved = await asyncio.gather(*(repository.save(request) for request in requests))
        assert len({record.id for record in saved}) == len(requests)
        loaded = await asyncio.gather(*(repository.get_by_id(record.id) for record in saved))
        assert loaded == saved
        assert [record.job for record in saved] == [request.job for request in requests]

    asyncio.run(save_and_load())
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == len(requests)
    assert database.engine.pool.checkedout() == 0


def test_failure_at_commit_boundary_never_returns_or_persists_a_record(
    database: Database, request_data: SaveJDRequest,
) -> None:
    repository = PostgresJobRepository(database.sessions, TEST_OWNER)

    def fail_before_commit(session: Session) -> None:
        session.execute(text("SELECT 1 / 0"))

    event.listen(database.sessions, "before_commit", fail_before_commit)
    try:
        with pytest.raises(JobRepositoryError, match="save"):
            asyncio.run(repository.save(request_data))
    finally:
        event.remove(database.sessions, "before_commit", fail_before_commit)
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 0
    saved = asyncio.run(repository.save(request_data))
    assert asyncio.run(repository.get_by_id(saved.id)) == saved
    assert database.engine.pool.checkedout() == 0


def test_pool_exhaustion_returns_503_and_recovers(
    database: Database, database_client: TestClient, request_data: SaveJDRequest,
) -> None:
    response = database_client.post("/save-jd-db", json=request_data.model_dump(mode="json"))
    assert response.status_code == 201
    saved = response.json()
    instance = get_database()
    assert instance is not None
    with instance.engine.connect():
        for response in (
            database_client.get(f"/jobs/{saved['id']}"),
            database_client.post("/save-jd-db", json=request_data.model_dump(mode="json")),
        ):
            assert response.status_code == 503
            assert response.json() == {"detail": "Job repository is unavailable."}
    assert database_client.get(f"/jobs/{saved['id']}").json() == saved
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 1
    assert instance.engine.pool.checkedout() == 0


def test_corrupt_stored_record_returns_sanitized_500_and_releases_session(
    database: Database, database_client: TestClient, request_data: SaveJDRequest,
) -> None:
    saved = asyncio.run(PostgresJobRepository(database.sessions, TEST_OWNER).save(request_data))
    with database.engine.begin() as connection:
        connection.execute(jobs.update().where(jobs.c.id == saved.id).values(
            skillset={"private_invalid_field": "diagnostic"}
        ))
    response = database_client.get(f"/jobs/{saved.id}")
    assert response.status_code == 500
    assert response.json() == {"detail": "Job retrieval failed."}
    assert get_database().engine.pool.checkedout() == 0
    with database.engine.begin() as connection:
        connection.execute(jobs.update().where(jobs.c.id == saved.id).values(
            skillset=request_data.job.skillset.model_dump(mode="json")
        ))
    assert database_client.get(f"/jobs/{saved.id}").status_code == 200


@pytest.mark.parametrize(
    "column,value,constraint",
    [
        ("title", " ", "jobs_title_not_blank"),
        ("company", " ", "jobs_company_not_blank"),
        ("location", " ", "jobs_location_not_blank"),
        ("linkedin_post", " ", "jobs_linkedin_post_not_blank"),
        ("s3_key", " ", "jobs_s3_key_not_blank"),
        ("skillset", [], "jobs_skillset_object"),
        ("requirements", [], "jobs_requirements_object"),
        ("metadata", [], "jobs_metadata_object"),
        ("raw_input", [], "jobs_raw_input_object"),
    ],
)
def test_all_named_check_constraints_are_enforced(
    database: Database, request_data: SaveJDRequest,
    column: str, value: object, constraint: str,
) -> None:
    values = request_data.job.model_dump(mode="json")
    values.update(
        id=uuid4(), linkedin_post=request_data.linkedin_post,
        raw_input=request_data.raw_input.model_dump(mode="json"), s3_key=None,
    )
    values[column] = value
    with pytest.raises(IntegrityError) as raised:
        with database.engine.begin() as connection:
            connection.execute(insert(jobs).values(**values))
    assert raised.value.orig.diag.constraint_name == constraint
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(jobs)) == 0


def test_server_defaults_and_primary_key(database: Database) -> None:
    job_id = uuid4()
    with database.engine.begin() as connection:
        row = connection.execute(insert(jobs).values(
            id=job_id, skillset={}, requirements={}, linkedin_post="Hiring developers.",
            raw_input={"skills": ["Python"]},
        ).returning(jobs)).mappings().one()
    assert row["metadata"] == {}
    assert row["created_at"].utcoffset() is not None
    assert row["s3_key"] is None
    with pytest.raises(IntegrityError) as raised:
        with database.engine.begin() as connection:
            connection.execute(insert(jobs).values(
                id=job_id, skillset={}, requirements={}, linkedin_post="Hiring developers.",
                raw_input={"skills": ["Python"]},
            ))
    assert raised.value.orig.diag.sqlstate == "23505"


def test_online_migration_uses_only_explicit_local_url(
    database: Database, migration_config: Config, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DATABASE_URL", database.engine.url.render_as_string(hide_password=False))
    get_settings.cache_clear()
    migration_config.attributes.pop("connection", None)
    command.downgrade(migration_config, "base")
    with database.engine.connect() as connection:
        assert not inspect(connection).has_table("jobs")
    command.upgrade(migration_config, "head")
    with database.engine.connect() as connection:
        assert compare_metadata(MigrationContext.configure(connection), metadata) == []
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0002_jobs_owner"


def test_verified_manual_table_can_be_stamped_without_losing_data(
    database: Database, migration_config: Config, request_data: SaveJDRequest,
) -> None:
    original = Path(__file__).resolve().parents[2] / "migrations" / "001_create_jobs.sql"
    with database.engine.begin() as connection:
        jobs.drop(connection)
        connection.execute(text("DROP TABLE alembic_version"))
        connection.execute(text(original.read_text(encoding="utf-8")))
        assert {c["name"] for c in inspect(connection).get_columns("jobs")} == set(jobs.c.keys()) - {"owner_id"}
        checks = {check["name"] for check in inspect(connection).get_check_constraints("jobs")}
        assert checks == {constraint.name for constraint in jobs.constraints if constraint.name}
        # Retain a genuine pre-ownership row through stamping and both upgrades.
        legacy_id = uuid4()
        connection.execute(jobs.insert().values(
            id=legacy_id, skillset={}, requirements={}, linkedin_post="Legacy hiring post",
            raw_input={"skills": ["Python"]},
        ))
        legacy = dict(connection.execute(text("SELECT * FROM jobs WHERE id=:id"),
                                         {"id": legacy_id}).mappings().one())
    with database.engine.begin() as connection:
        migration_config.attributes["connection"] = connection
        command.stamp(migration_config, "0001_jobs")
        command.upgrade(migration_config, "head")
        current = dict(connection.execute(text("SELECT * FROM jobs WHERE id=:id"),
                                          {"id": legacy_id}).mappings().one())
        assert current.pop("owner_id") is None
        assert current == legacy
        assert compare_metadata(MigrationContext.configure(connection), metadata) == []
    repository = PostgresJobRepository(database.sessions, TEST_OWNER)
    assert asyncio.run(repository.get_by_id(legacy_id)) is None
    saved = asyncio.run(repository.save(request_data))
    assert asyncio.run(repository.get_by_id(saved.id)) == saved
