"""Resume routes coexist with the shared JD API without cloud access."""
from auth_helpers import authenticated_app, TEST_OWNER
from fastapi.testclient import TestClient
from app.main import create_app
from app.features.resumes.storage import LocalResumeStore
from test_resume_parser import SAMPLE


def test_shared_upload_retrieve_and_jd_routes(tmp_path):
    root=tmp_path/'resumes'
    with TestClient(authenticated_app(create_app(resume_store=LocalResumeStore(root)))) as client:
        paths=client.get('/openapi.json').json()['paths']
        for path in ('/ai-parser','/save-jd-db','/jobs/{job_id}','/api/v1/parse'):
            assert path in paths
        assert client.get('/resumes/ui').status_code==200
        assert client.post('/ai-parser',json={'raw_jd':'Python developer'}).status_code==503
        result=client.post('/api/v1/parse',files={'file':('example.txt',SAMPLE)})
        assert result.status_code==200
        assert result.json()['persisted'] is False
        assert not root.exists()
        result=client.post('/api/v1/parse?persist=true',files={'file':('example.txt',SAMPLE)})
        assert result.status_code==201
        body=result.json()
        assert 'pages' not in body['document']
        assert client.get('/api/v1/resumes/'+body['document']['id']).json()==body['document']
        assert 'pages' in client.get(body['diagnostics_url']).json()
        assert client.post('/api/v1/parse?persist=true',files={'file':('example.txt',SAMPLE)}).status_code==200


def test_resume_size_guard_does_not_change_jd_requests(tmp_path):
    from app.features.resumes.documents import MAX_BYTES
    with TestClient(authenticated_app(create_app(resume_store=LocalResumeStore(tmp_path)))) as client:
        assert client.post('/api/v1/parse',content=b'',headers={'content-length':str(MAX_BYTES+128*1024+1)}).status_code==413
        assert client.post('/ai-parser',json={}).status_code==422


def test_configured_resume_directory(monkeypatch, tmp_path):
    from app.core.config import get_settings
    root=tmp_path/'configured'
    monkeypatch.setenv('RESUME_DATA_DIR',str(root))
    get_settings.cache_clear()
    try:
        with TestClient(authenticated_app(create_app())) as client:
            response=client.post('/api/v1/parse?persist=true',files={'file':('example.txt',SAMPLE)})
            assert response.status_code==201
            assert (root/str(TEST_OWNER)/'resumes'/(response.json()['document']['id']+'.json')).is_file()
    finally:
        get_settings.cache_clear()
