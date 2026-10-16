from uuid import uuid4
from unittest.mock import Mock
from datetime import datetime, timezone
import pytest
from fastapi.testclient import TestClient
from app.main import create_app
from app.core.config import get_settings
from app.features.resumes.database_api import get_resume_repository
from app.features.resumes.repository import candidate_email, ResumeDatabaseUnavailable
from app.features.resumes.service import parse_document
from app.features.resumes.storage import LocalResumeStore
from test_resume_parser import SAMPLE


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('RESUME_API_TOKEN', 'test-backend-token')
    get_settings.cache_clear()
    app = create_app(resume_store=LocalResumeStore(tmp_path))
    with TestClient(app) as client:
        yield client
    get_settings.cache_clear()


AUTH = {'Authorization': 'Bearer test-backend-token'}


def saved_row():
    record = parse_document(SAMPLE, 'resume.txt')
    return dict(id=uuid4(), candidate_id=uuid4(), file_sha256=record.source.sha256,
                original_filename='resume.txt', document=record.model_dump(mode='json'),
                created_at=datetime(2026, 10, 16, 12, 0, tzinfo=timezone.utc))


def test_credentials_required_and_database_unconfigured(client):
    assert client.get(f'/api/v1/database/candidates/{uuid4()}').status_code == 401
    assert client.get(f'/api/v1/database/candidates/{uuid4()}', headers=AUTH).status_code == 503


def test_disabled_without_token(client, monkeypatch):
    monkeypatch.setenv('RESUME_API_TOKEN', '')
    get_settings.cache_clear()
    assert client.get(f'/api/v1/database/candidates/{uuid4()}', headers=AUTH).status_code == 503


def test_upload_document_and_retry_status(client):
    repository = Mock()
    repository.save.return_value = (saved_row(), True)
    client.app.dependency_overrides[get_resume_repository] = lambda: repository
    response = client.post('/api/v1/database/resumes', headers=AUTH, files={'file': ('resume.txt', SAMPLE)})
    assert response.status_code == 201
    record, email = repository.save.call_args.args
    assert email == 'jordan.taylor@example.com'
    assert record.source.sha256
    repository.save.return_value = (response.json()['resume'], False)
    assert client.post('/api/v1/database/resumes', headers=AUTH, files={'file': ('resume.txt', SAMPLE)}).status_code == 200


def test_missing_email_requires_explicit_identity(client):
    repository = Mock()
    repository.save.return_value = (saved_row(), True)
    client.app.dependency_overrides[get_resume_repository] = lambda: repository
    data = SAMPLE.replace(b'jordan.taylor@example.com', b'')
    assert client.post('/api/v1/database/resumes', headers=AUTH, files={'file': ('resume.txt', data)}).status_code == 422
    repository.save.assert_not_called()
    assert client.post('/api/v1/database/resumes', headers=AUTH, files={'file': ('resume.txt', data)},
                       data={'candidate_email': ' JORDAN@example.com '}).status_code == 201
    assert repository.save.call_args.args[1] == 'jordan@example.com'


def test_database_errors_are_sanitized_and_not_found(client, tmp_path):
    repository = Mock()
    repository.save.side_effect = ResumeDatabaseUnavailable('secret database URL')
    repository.get_candidate.return_value = None
    repository.get_resume.return_value = None
    client.app.dependency_overrides[get_resume_repository] = lambda: repository
    response = client.post('/api/v1/database/resumes', headers=AUTH, files={'file': ('resume.txt', SAMPLE)})
    assert response.status_code == 503
    assert 'secret' not in response.text
    originals = list((tmp_path / 'originals').iterdir())
    assert len(originals) == 1
    assert originals[0].read_bytes() == SAMPLE
    for resource in ['candidates', 'resumes']:
        assert client.get(f'/api/v1/database/{resource}/{uuid4()}', headers=AUTH).status_code == 404
        assert client.get(f'/api/v1/database/{resource}/invalid', headers=AUTH).status_code == 422


def test_ambiguous_email_and_invalid_override():
    record = parse_document(SAMPLE, 'resume.txt')
    record.candidate.contact.emails.append('another@example.com')
    with pytest.raises(ValueError, match='multiple emails'):
        candidate_email(record)
    with pytest.raises(ValueError, match='valid'):
        candidate_email(record, 'not-an-email')


def test_upload_and_get_use_identical_utc_serialization(client):
    repository = Mock()
    row = saved_row()
    repository.save.return_value = (row, True)
    repository.get_resume.return_value = row
    client.app.dependency_overrides[get_resume_repository] = lambda: repository
    first = client.post('/api/v1/database/resumes', headers=AUTH,
                        files={'file': ('resume.txt', SAMPLE)})
    assert first.status_code == 201
    expected = first.json()['resume']
    assert expected['created_at'] == '2026-10-16T12:00:00Z'
    assert expected['document'] == row['document']
    retrieved = client.get(f"/api/v1/database/resumes/{row['id']}", headers=AUTH)
    assert retrieved.status_code == 200
    assert retrieved.json() == expected
    repository.save.return_value = (row, False)
    duplicate = client.post('/api/v1/database/resumes', headers=AUTH,
                            files={'file': ('resume.txt', SAMPLE)})
    assert duplicate.status_code == 200
    assert duplicate.json() == {'created': False, 'resume': expected}
