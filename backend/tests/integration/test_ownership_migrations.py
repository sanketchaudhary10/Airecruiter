"""Ownership migrations against disposable localhost PostgreSQL only.

These tests start at the baseline and use SQL to exercise the follow-up migrations.
"""
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.features.jobs.table import jobs
from app.features.resumes.tables import candidates, resumes


pytestmark = pytest.mark.integration
BACKEND = Path(__file__).resolve().parents[2]
FILE_HASH = "a" * 64


@pytest.fixture
def job_schema_revision():
    return "0001_jobs"


def migrate(connection, config_name, revision="head", *, downgrade=False):
    config = Config(str(BACKEND / config_name))
    config.attributes["connection"] = connection
    operation = command.downgrade if downgrade else command.upgrade
    operation(config, revision)


def insert_candidate(connection, owner, email="candidate@example.com"):
    candidate_id = uuid4()
    connection.execute(text("""
        INSERT INTO candidates (id, owner_id, email_normalized)
        VALUES (:id, :owner, :email)
    """), {"id": candidate_id, "owner": owner, "email": email})
    return candidate_id


def insert_resume(connection, candidate_id, owner):
    resume_id = uuid4()
    connection.execute(text("""
        INSERT INTO resumes
            (id, candidate_id, owner_id, file_sha256, original_filename, document)
        VALUES (:id, :candidate, :owner, :hash, 'synthetic.txt', '{}'::jsonb)
    """), {"id": resume_id, "candidate": candidate_id, "owner": owner, "hash": FILE_HASH})
    return resume_id


def assert_rejected(database, statement, parameters, sqlstate):
    with pytest.raises(IntegrityError) as raised:
        with database.engine.begin() as connection:
            connection.execute(text(statement), parameters)
    assert raised.value.orig.diag.sqlstate == sqlstate


@pytest.fixture
def legacy_data(database):
    assert database.engine.url.host == "127.0.0.1"
    job_id, candidate_id, resume_id = uuid4(), uuid4(), uuid4()
    with database.engine.begin() as connection:
        migrate(connection, "resume-alembic.ini", "0001_candidate_resumes")
        connection.execute(jobs.insert().values(
            id=job_id, title="Synthetic role", skillset={}, requirements={},
            linkedin_post="Synthetic hiring post", raw_input={"skills": ["Python"]},
        ))
        connection.execute(candidates.insert().values(
            id=candidate_id, full_name="Synthetic Candidate", email_normalized="legacy@example.com",
        ))
        connection.execute(resumes.insert().values(
            id=resume_id, candidate_id=candidate_id, file_sha256=FILE_HASH,
            original_filename="legacy.txt", document={"legacy_evidence": ["retain exactly"]},
        ))
        snapshots = {
            name: dict(connection.execute(text(f"SELECT * FROM {name}")).mappings().one())
            for name in ("jobs", "candidates", "resumes")
        }
    return snapshots


def test_jobs_upgrade_is_additive_idempotent_and_independent(database, legacy_data):
    with database.engine.begin() as connection:
        migrate(connection, "alembic.ini")
        migrate(connection, "alembic.ini")
        row = dict(connection.execute(text("SELECT * FROM jobs")).mappings().one())
        assert row.pop("owner_id") is None
        assert row == legacy_data["jobs"]
        column = next(c for c in inspect(connection).get_columns("jobs") if c["name"] == "owner_id")
        assert column["nullable"] and column["default"] is None
        assert str(column["type"]) == "UUID"
        assert "owner_id" not in {c["name"] for c in inspect(connection).get_columns("candidates")}
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0002_jobs_owner"
        assert connection.scalar(text("SELECT version_num FROM resume_alembic_version")) == "0001_candidate_resumes"


def test_resume_upgrade_preserves_data_and_database_permissions(database, legacy_data):
    with database.engine.begin() as connection:
        before = connection.execute(text("""
            SELECT relname, relrowsecurity, relacl::text FROM pg_class
            WHERE relname IN ('jobs', 'candidates', 'resumes') ORDER BY relname
        """)).all()
        migrate(connection, "resume-alembic.ini")
        migrate(connection, "resume-alembic.ini")
        for name in ("candidates", "resumes"):
            row = dict(connection.execute(text(f"SELECT * FROM {name}")).mappings().one())
            assert row.pop("owner_id") is None
            assert row == legacy_data[name]
            column = next(c for c in inspect(connection).get_columns(name) if c["name"] == "owner_id")
            assert column["nullable"] and column["default"] is None
            assert str(column["type"]) == "UUID"
        after = connection.execute(text("""
            SELECT relname, relrowsecurity, relacl::text FROM pg_class
            WHERE relname IN ('jobs', 'candidates', 'resumes') ORDER BY relname
        """)).all()
        assert before == after
        assert dict(connection.execute(text("SELECT * FROM jobs")).mappings().one()) == legacy_data["jobs"]
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0001_jobs"
        assert connection.scalar(text("SELECT version_num FROM resume_alembic_version")) == "0002_resume_owners"


def test_candidate_email_deduplicates_per_owner_and_within_legacy_namespace(database, legacy_data):
    owner_a, owner_b = uuid4(), uuid4()
    with database.engine.begin() as connection:
        migrate(connection, "resume-alembic.ini")
        candidate_a = insert_candidate(connection, owner_a, "legacy@example.com")
        candidate_b = insert_candidate(connection, owner_b, "legacy@example.com")
        assert candidate_a != candidate_b
    statement = "INSERT INTO candidates (id, owner_id, email_normalized) VALUES (:id, :owner, :email)"
    for owner in (owner_a, owner_b, None):
        assert_rejected(database, statement,
                        {"id": uuid4(), "owner": owner, "email": "legacy@example.com"}, "23505")
    with database.engine.connect() as connection:
        assert connection.scalar(text("SELECT count(*) FROM candidates")) == 3


def test_resume_owner_relationships_and_file_deduplication(database, legacy_data):
    owner_a, owner_b = uuid4(), uuid4()
    with database.engine.begin() as connection:
        migrate(connection, "resume-alembic.ini")
        candidate_a = insert_candidate(connection, owner_a)
        # Keep the owner-update FK check independent of owner/email uniqueness.
        candidate_b = insert_candidate(connection, owner_b, "other-candidate@example.com")
        resume_a = insert_resume(connection, candidate_a, owner_a)
        resume_b = insert_resume(connection, candidate_b, owner_b)
        assert resume_a != resume_b  # Identical file hashes, independent recruiters.

    statement = """
        INSERT INTO resumes (id, candidate_id, owner_id, file_sha256, original_filename, document)
        VALUES (:id, :candidate, :owner, :hash, 'synthetic.txt', '{}'::jsonb)
    """
    for candidate, owner, expected in (
        (candidate_a, owner_a, "23505"),  # Same owner's exact retry is a duplicate.
        (candidate_b, owner_a, "23503"),  # Cannot attach to another owner's candidate.
        (legacy_data["candidates"]["id"], owner_a, "23503"),  # Assigned -> unassigned is invalid.
        (uuid4(), None, "23503"),  # Original FK still checks unassigned rows.
    ):
        assert_rejected(database, statement,
                        {"id": uuid4(), "candidate": candidate, "owner": owner,
                         "hash": FILE_HASH if expected == "23505" else "b" * 64}, expected)
    assert_rejected(database, "UPDATE resumes SET owner_id=:owner WHERE id=:id",
                    {"owner": owner_b, "id": resume_a}, "23503")
    assert_rejected(database, "UPDATE candidates SET owner_id=:owner WHERE id=:id",
                    {"owner": owner_b, "id": candidate_a}, "23503")


def test_consistent_legacy_backfill_does_not_rewrite_resume_evidence(database, legacy_data):
    owner = uuid4()
    with database.engine.begin() as connection:
        migrate(connection, "resume-alembic.ini")
        connection.execute(text("UPDATE candidates SET owner_id=:owner WHERE id=:id"),
                           {"owner": owner, "id": legacy_data["candidates"]["id"]})
        # NULL owners are a documented transitional state, not a claim of isolation.
        assert connection.scalar(text("SELECT owner_id FROM resumes")) is None
        connection.execute(text("UPDATE resumes SET owner_id=:owner WHERE id=:id"),
                           {"owner": owner, "id": legacy_data["resumes"]["id"]})
        row = dict(connection.execute(text("SELECT * FROM resumes")).mappings().one())
        assert row.pop("owner_id") == owner
        assert row == legacy_data["resumes"]


def test_unassigned_legacy_rows_can_round_trip_both_followups_without_data_loss(database, legacy_data):
    with database.engine.begin() as connection:
        migrate(connection, "alembic.ini")
        migrate(connection, "resume-alembic.ini")
        migrate(connection, "resume-alembic.ini", "0001_candidate_resumes", downgrade=True)
        migrate(connection, "alembic.ini", "0001_jobs", downgrade=True)
        for name in ("jobs", "candidates", "resumes"):
            assert "owner_id" not in {c["name"] for c in inspect(connection).get_columns(name)}
            row = dict(connection.execute(text(f"SELECT * FROM {name}")).mappings().one())
            assert row == legacy_data[name]
        uniques = {u["name"] for u in inspect(connection).get_unique_constraints("candidates")}
        assert "candidates_email_normalized_key" in uniques
        migrate(connection, "alembic.ini")
        migrate(connection, "resume-alembic.ini")


@pytest.mark.parametrize("config_name,table,baseline", [
    ("alembic.ini", "jobs", "0001_jobs"),
    ("resume-alembic.ini", "candidates", "0001_candidate_resumes"),
    ("resume-alembic.ini", "resumes", "0001_candidate_resumes"),
])
def test_downgrade_refuses_to_discard_assigned_owners(database, legacy_data, config_name, table, baseline):
    owner = uuid4()
    with database.engine.begin() as connection:
        migrate(connection, config_name)
        if table == "resumes":
            connection.execute(text("UPDATE candidates SET owner_id=:owner"), {"owner": owner})
        connection.execute(text(f"UPDATE {table} SET owner_id=:owner"), {"owner": owner})
    with pytest.raises(DBAPIError, match="assigned owners exist"):
        with database.engine.begin() as connection:
            migrate(connection, config_name, baseline, downgrade=True)
    with database.engine.connect() as connection:
        assert connection.scalar(text(f"SELECT owner_id FROM {table}")) == owner
        version_table = "alembic_version" if table == "jobs" else "resume_alembic_version"
        expected = "0002_jobs_owner" if table == "jobs" else "0002_resume_owners"
        assert connection.scalar(text(f"SELECT version_num FROM {version_table}")) == expected
