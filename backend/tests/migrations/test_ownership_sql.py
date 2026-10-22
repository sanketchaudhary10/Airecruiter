"""Offline ownership migration checks; never open a database connection."""
from io import StringIO
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory


BACKEND = Path(__file__).resolve().parents[2]


def rendered_sql(config_name: str, revision_range: str, *, downgrade: bool = False) -> str:
    output = StringIO()
    config = Config(str(BACKEND / config_name), output_buffer=output)
    operation = command.downgrade if downgrade else command.upgrade
    operation(config, revision_range, sql=True)
    return output.getvalue()


@pytest.mark.parametrize("config_name,baseline,head", [
    ("alembic.ini", "0001_jobs", "0002_jobs_owner"),
    ("resume-alembic.ini", "0001_candidate_resumes", "0002_resume_owners"),
])
def test_ownership_is_a_followup_in_each_independent_stream(config_name, baseline, head):
    script = ScriptDirectory.from_config(Config(str(BACKEND / config_name)))
    assert script.get_heads() == [head]
    assert script.get_revision(head).down_revision == baseline
    sql = rendered_sql(config_name, f"{baseline}:head")
    assert "ADD COLUMN owner_id UUID" in sql
    assert "NOT NULL" not in sql
    assert "DEFAULT" not in sql
    assert "auth.users" not in sql
    assert "ROW LEVEL SECURITY" not in sql
    assert "GRANT " not in sql and "REVOKE " not in sql
    assert "DELETE FROM" not in sql and "TRUNCATE" not in sql and "DROP TABLE" not in sql
    # Only Alembic's own version row is updated, never legacy business records.
    assert "UPDATE jobs" not in sql and "UPDATE candidates" not in sql and "UPDATE resumes" not in sql


def test_jobs_ownership_sql_never_modifies_resume_tables():
    sql = rendered_sql("alembic.ini", "0001_jobs:head")
    assert "CREATE INDEX ix_jobs_owner_id ON jobs (owner_id)" in sql
    assert "candidates" not in sql and "resumes" not in sql
    assert "resume_alembic_version" not in sql


def test_resume_ownership_sql_preserves_legacy_and_enforces_assigned_owners():
    sql = rendered_sql("resume-alembic.ini", "0001_candidate_resumes:head")
    assert "UNIQUE (owner_id, email_normalized)" in sql
    assert "UNIQUE (owner_id, id)" in sql
    assert "ON candidates (email_normalized) WHERE owner_id IS NULL" in sql
    assert "DROP CONSTRAINT candidates_email_normalized_key" in sql
    assert "FOREIGN KEY (owner_id, candidate_id)" in sql
    assert "REFERENCES candidates (owner_id, id) MATCH SIMPLE" in sql
    assert "ON DELETE RESTRICT" in sql
    # Keep the old FK and file-dedup rule intact, especially for NULL owners.
    assert "DROP CONSTRAINT resumes_candidate_id_fkey" not in sql
    assert "DROP CONSTRAINT resumes_candidate_file_unique" not in sql
    assert "ALTER TABLE jobs" not in sql and "CREATE TABLE jobs" not in sql
    assert "UPDATE resume_alembic_version" in sql


@pytest.mark.parametrize("config_name,revision_range,tables", [
    ("alembic.ini", "0002_jobs_owner:0001_jobs", "jobs"),
    ("resume-alembic.ini", "0002_resume_owners:0001_candidate_resumes", "candidates, resumes"),
])
def test_downgrade_guards_against_ownership_loss(config_name, revision_range, tables):
    sql = rendered_sql(config_name, revision_range, downgrade=True)
    assert f"LOCK TABLE {tables} IN ACCESS EXCLUSIVE MODE" in sql
    assert "WHERE owner_id IS NOT NULL" in sql
    assert sql.index("RAISE EXCEPTION") < sql.index("DROP COLUMN owner_id")
    assert "DROP TABLE" not in sql and "DELETE FROM" not in sql
