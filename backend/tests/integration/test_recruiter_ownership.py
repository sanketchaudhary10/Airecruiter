"""Real PostgreSQL repository isolation on the prepared ownership schema."""
import asyncio
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import select

from app.features.jobs.repository import PostgresJobRepository
from app.features.jobs.schemas import SaveJDRequest
from app.features.jobs.table import jobs, metadata as jobs_metadata
from app.features.resumes.repository import PostgresResumeRepository
from app.features.resumes.service import parse_document
from app.features.resumes.tables import candidates, resumes, metadata as resume_metadata


pytestmark = pytest.mark.integration
SAMPLE = b"Jordan Taylor\njordan@example.com\nSkills\nPython, SQL\n"


@pytest.fixture
def owned_database(database):
    config = Config(str(Path(__file__).resolve().parents[2] / "resume-alembic.ini"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    return database


def test_jobs_repositories_hide_other_owners_and_unassigned_records(owned_database):
    database = owned_database
    owner_a, owner_b, legacy_id = uuid4(), uuid4(), uuid4()
    request = SaveJDRequest.model_validate({
        "job": {"title": "Developer"}, "linkedin_post": "Hiring developers.",
        "raw_input": {"skills": ["Python"]},
    })
    with database.engine.begin() as connection:
        connection.execute(jobs.insert().values(
            id=legacy_id, skillset={}, requirements={}, linkedin_post="Legacy",
            raw_input={"skills": ["Python"]},
        ))
    alice = PostgresJobRepository(database.sessions, owner_a)
    bob = PostgresJobRepository(database.sessions, owner_b)
    saved = asyncio.run(alice.save(request))
    assert asyncio.run(alice.get_by_id(saved.id)) == saved
    assert asyncio.run(bob.get_by_id(saved.id)) is None
    assert asyncio.run(alice.get_by_id(legacy_id)) is None
    assert asyncio.run(bob.get_by_id(legacy_id)) is None
    with database.engine.connect() as connection:
        assert connection.scalar(select(jobs.c.owner_id).where(jobs.c.id == saved.id)) == owner_a
        assert connection.scalar(select(jobs.c.owner_id).where(jobs.c.id == legacy_id)) is None


def test_resume_repositories_scope_deduplication_and_ignore_legacy(owned_database):
    database = owned_database
    owner_a, owner_b, legacy_id, legacy_resume_id = uuid4(), uuid4(), uuid4(), uuid4()
    record = parse_document(SAMPLE, "resume.txt")
    with database.engine.begin() as connection:
        connection.execute(candidates.insert().values(id=legacy_id, email_normalized="jordan@example.com"))
        connection.execute(resumes.insert().values(
            id=legacy_resume_id, candidate_id=legacy_id, file_sha256=record.source.sha256,
            original_filename="legacy.txt", document=record.model_dump(mode="json"),
        ))
    alice = PostgresResumeRepository(database.sessions, owner_a)
    bob = PostgresResumeRepository(database.sessions, owner_b)
    saved_a, created_a = alice.save(record, "jordan@example.com")
    saved_b, created_b = bob.save(record, "jordan@example.com")
    assert created_a and created_b
    assert saved_a["candidate_id"] != saved_b["candidate_id"]
    assert saved_a["id"] != saved_b["id"]
    for own, other, saved in ((alice, bob, saved_a), (bob, alice, saved_b)):
        assert own.save(record, "jordan@example.com") == (saved, False)
        assert own.get_resume(saved["id"]) == saved
        assert other.get_resume(saved["id"]) is None
        assert other.get_candidate(saved["candidate_id"]) is None
        assert own.get_candidate(legacy_id) is None
        assert own.get_resume(legacy_resume_id) is None
    with database.engine.connect() as connection:
        assert set(connection.scalars(select(candidates.c.owner_id))) == {None, owner_a, owner_b}


def test_ownership_models_match_both_migration_heads(owned_database):
    with owned_database.engine.connect() as connection:
        for metadata in (jobs_metadata, resume_metadata):
            context = MigrationContext.configure(connection, opts={
                "compare_server_default": True,
                "include_object": lambda obj, name, type_, reflected, compare_to:
                    type_ != "table" or name in metadata.tables,
            })
            assert compare_metadata(context, metadata) == []
