from io import StringIO
from pathlib import Path
from alembic import command
from alembic.config import Config


def test_resume_migrations_are_independent_and_private():
    output = StringIO()
    config = Config(str(Path(__file__).resolve().parents[2] / 'resume-alembic.ini'), output_buffer=output)
    command.upgrade(config, 'head', sql=True)
    sql = output.getvalue()
    assert 'CREATE TABLE candidates' in sql
    assert 'CREATE TABLE resumes' in sql
    assert 'resume_alembic_version' in sql
    assert 'CREATE TABLE jobs' not in sql
    assert 'REFERENCES jobs' not in sql
    assert 'ALTER TABLE candidates ENABLE ROW LEVEL SECURITY' in sql
    assert 'ALTER TABLE resumes ENABLE ROW LEVEL SECURITY' in sql
    assert "FROM pg_roles WHERE rolname = client_role" in sql
    assert 'REVOKE ALL ON TABLE candidates, resumes, resume_alembic_version FROM PUBLIC' in sql
