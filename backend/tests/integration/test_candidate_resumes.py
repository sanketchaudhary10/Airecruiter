from auth_helpers import authenticated_app, TEST_OWNER
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import pytest
from sqlalchemy import select, func, text
from sqlalchemy.exc import IntegrityError
from pathlib import Path
from alembic import command
from alembic.config import Config
from app.features.resumes.repository import PostgresResumeRepository, ResumeDatabaseUnavailable
from app.features.resumes.service import parse_document
from app.features.resumes.tables import candidates, resumes

pytestmark = pytest.mark.integration
SAMPLE = b'Jordan Taylor\njordan@example.com\nSkills\nPython, SQL\n'


@pytest.fixture(autouse=True)
def migrate_resume_tables(database):
    config = Config(str(Path(__file__).resolve().parents[2] / 'resume-alembic.ini'))
    with database.engine.begin() as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, 'head')


def test_resume_migrations_leave_jobs_intact(database):
    config = Config(str(Path(__file__).resolve().parents[2] / 'resume-alembic.ini'))
    with database.engine.begin() as connection:
        assert connection.scalar(text('SELECT version_num FROM alembic_version')) == '0002_jobs_owner'
        config.attributes['connection'] = connection
        command.downgrade(config, 'base')
        assert connection.scalar(text("SELECT to_regclass('jobs')")) == 'jobs'
        assert connection.scalar(text("SELECT to_regclass('candidates')")) is None
        command.upgrade(config, 'head')


def test_versions_deduplication_and_complete_storage(database):
    repo = PostgresResumeRepository(database.sessions, TEST_OWNER)
    first = parse_document(SAMPLE, 'one.txt')
    row, created = repo.save(first, 'jordan@example.com')
    assert created
    assert repo.save(first, 'jordan@example.com') == (row, False)
    second = parse_document(SAMPLE + b'Docker\n', 'two.txt')
    version, created = repo.save(second, 'jordan@example.com')
    assert created and version['id'] != row['id']
    assert version['candidate_id'] == row['candidate_id']
    assert repo.get_resume(row['id']) == row
    assert repo.get_candidate(row['candidate_id'])['email_normalized'] == 'jordan@example.com'
    assert row['document'] == first.model_dump(mode='json')
    assert row['document']['schema_version'] == '1.5'
    assert row['document']['skills'][0]['evidence']
    assert 'pages' in row['document'] and 'raw_text' in row['document']
    assert 'field_evidence' in row['document']
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(candidates)) == 1
        assert connection.scalar(select(func.count()).select_from(resumes)) == 2


def test_concurrent_retries_create_one_candidate_and_resume(database):
    repo = PostgresResumeRepository(database.sessions, TEST_OWNER)
    record = parse_document(SAMPLE, 'resume.txt')
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: repo.save(record, 'jordan@example.com'), range(4)))
    assert sum(created for _, created in results) == 1
    assert len({row['id'] for row, _ in results}) == 1
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(candidates)) == 1


def test_failed_resume_insert_rolls_back_candidate(database):
    record = parse_document(SAMPLE, 'resume.txt')
    record.source.sha256 = 'invalid'
    with pytest.raises(ResumeDatabaseUnavailable):
        PostgresResumeRepository(database.sessions, TEST_OWNER).save(record, 'jordan@example.com')
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(candidates)) == 0


def test_foreign_key_and_rls(database):
    with database.engine.begin() as connection:
        enabled = connection.execute(text("SELECT relname, relrowsecurity FROM pg_class WHERE relname IN ('candidates', 'resumes')")).all()
        assert dict(enabled) == {'candidates': True, 'resumes': True}
    with pytest.raises(IntegrityError):
        with database.engine.begin() as connection:
            connection.execute(resumes.insert().values(id=uuid4(), candidate_id=uuid4(),
                file_sha256='a'*64, original_filename='resume.txt', document={}))


def test_upload_duplicate_update_retrieve_and_original_preservation(database, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.features.resumes.database_api import get_resume_repository
    from app.features.resumes.storage import LocalResumeStore
    store = LocalResumeStore(tmp_path)
    app = create_app(resume_store=store)
    app.dependency_overrides[get_resume_repository] = lambda: PostgresResumeRepository(database.sessions, TEST_OWNER)
    with TestClient(authenticated_app(app)) as client:
        def upload(data):
            return client.post('/api/v1/database/resumes',
                               files={'file': ('resume.txt', data)})
        first = upload(SAMPLE)
        assert first.status_code == 201
        saved = first.json()['resume']
        document = saved['document']
        assert first.json()['created'] is True
        original = tmp_path / str(TEST_OWNER) / document['source']['stored_path']
        local_json = tmp_path / str(TEST_OWNER) / 'resumes' / (document['id'] + '.json')
        snapshots = [(p, p.read_bytes(), p.stat().st_mtime_ns) for p in (original, local_json)]
        assert original.read_bytes() == SAMPLE
        assert document == store.for_owner(TEST_OWNER).get(document['id']).model_dump(mode='json')
        duplicate = upload(SAMPLE)
        assert duplicate.status_code == 200
        assert duplicate.json() == {'created': False, 'resume': saved}
        updated_bytes = SAMPLE + b'Docker\n'
        updated = upload(updated_bytes)
        assert updated.status_code == 201
        newer = updated.json()['resume']
        assert newer['candidate_id'] == saved['candidate_id']
        assert newer['id'] != saved['id']
        assert newer['file_sha256'] != saved['file_sha256']
        assert (tmp_path / str(TEST_OWNER) / newer['document']['source']['stored_path']).read_bytes() == updated_bytes
        for p, contents, mtime in snapshots:
            assert p.read_bytes() == contents
            assert p.stat().st_mtime_ns == mtime
        for row in (saved, newer):
            result = client.get('/api/v1/database/resumes/' + row['id'])
            assert result.status_code == 200
            assert result.json() == row
        with database.engine.connect() as c:
            assert c.scalar(select(func.count()).select_from(candidates)) == 1
            assert c.scalar(select(func.count()).select_from(resumes)) == 2


def test_schema_matches_models_and_rerunning_migration_is_noop(database):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    from app.features.resumes.tables import metadata
    repo = PostgresResumeRepository(database.sessions, TEST_OWNER)
    saved, _ = repo.save(parse_document(SAMPLE, 'resume.txt'), 'jordan@example.com')
    config = Config(str(Path(__file__).resolve().parents[2] / 'resume-alembic.ini'))
    with database.engine.begin() as connection:
        config.attributes['connection'] = connection
        command.upgrade(config, 'head')
        context = MigrationContext.configure(connection, opts={
            'compare_server_default': True,
            'include_object': lambda obj, name, type_, reflected, compare_to:
                type_ != 'table' or name in metadata.tables,
        })
        assert compare_metadata(context, metadata) == []
    assert repo.get_resume(saved['id']) == saved


def test_supabase_roles_have_no_table_permissions(database):
    # These roles exist only in this disposable local cluster, never in live Supabase.
    config = Config(str(Path(__file__).resolve().parents[2] / 'resume-alembic.ini'))
    with database.engine.begin() as connection:
        config.attributes['connection'] = connection
        command.downgrade(config, 'base')
        for role in ('anon', 'authenticated'):
            connection.execute(text(f'CREATE ROLE {role}'))
            connection.execute(text(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO {role}'))
        try:
            command.upgrade(config, 'head')
            for role in ('anon', 'authenticated'):
                for table in ('candidates', 'resumes', 'resume_alembic_version'):
                    for privilege in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES', 'TRIGGER'):
                        assert not connection.scalar(text('SELECT has_table_privilege(:role, :table, :privilege)'),
                            {'role': role, 'table': table, 'privilege': privilege})
        finally:
            for role in ('anon', 'authenticated'):
                connection.execute(text(f'ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {role}'))
                # Alembic's bookkeeping table is not a candidate/resume data table.
                connection.execute(text(f'REVOKE ALL ON TABLE resume_alembic_version FROM {role}'))
                connection.execute(text(f'DROP ROLE {role}'))


def test_email_identity_limitations_are_explicit(database):
    from app.features.resumes.repository import candidate_email
    repo = PostgresResumeRepository(database.sessions, TEST_OWNER)
    record = parse_document(SAMPLE, 'resume.txt')
    email = candidate_email(record, ' JORDAN@EXAMPLE.COM ')
    first, _ = repo.save(record, email)
    # A changed address creates a new candidate; no name-based automatic merge.
    changed, _ = repo.save(record, candidate_email(record, 'new@example.com'))
    assert changed['candidate_id'] != first['candidate_id']
    # A shared address reuses the candidate under this deliberately limited MVP rule.
    other = parse_document(SAMPLE.replace(b'Jordan Taylor', b'Another Person'), 'other.txt')
    shared, _ = repo.save(other, email)
    assert shared['candidate_id'] == first['candidate_id']
    assert shared['document']['candidate']['full_name'] != first['document']['candidate']['full_name']
