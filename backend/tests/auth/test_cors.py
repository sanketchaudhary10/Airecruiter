import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.features.resumes.api import create_app as create_resume_app
from app.main import create_app


@pytest.mark.parametrize("factory", [create_app, create_resume_app])
def test_cors_from_environment(factory, monkeypatch, credentials):
    origin = "https://airecruiter-test.vercel.app"
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f'["http://localhost:3000","{origin}"]')
    get_settings.cache_clear()
    with TestClient(factory()) as client:
        headers = {"Origin": origin, "Access-Control-Request-Method": "POST",
                   "Access-Control-Request-Headers": "authorization,content-type"}
        response = client.options("/api/v1/parse", headers=headers)
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "authorization" in response.headers["access-control-allow-headers"].lower()
        assert "access-control-allow-credentials" not in response.headers
        credentials.opener.open.assert_not_called()

        response = client.get("/api/v1/resumes", headers={"Origin": origin})
        assert response.status_code == 401
        assert response.headers["access-control-allow-origin"] == origin
        response = client.get("/api/v1/resumes", headers={"Origin": origin,
                              "Authorization": f"Bearer {credentials.token()}"})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin

        for untrusted in ("https://evil.example", "https://evil.vercel.app", "null"):
            headers["Origin"] = untrusted
            response = client.options("/api/v1/parse", headers=headers)
            assert response.status_code == 400
            assert "access-control-allow-origin" not in response.headers
            response = client.get("/api/v1/resumes", headers={"Origin": untrusted})
            assert response.status_code == 401
            assert "access-control-allow-origin" not in response.headers


@pytest.mark.parametrize("origins", ["*", '["https://*.vercel.app"]', '["https://example.com/path"]',
                                     '["https://user:secret@example.com"]', '["null"]',
                                     '["https://example.com/"]', '[123]'])
def test_invalid_origins_fail_configuration(origins, monkeypatch):
    with monkeypatch.context() as scoped:
        scoped.setenv("CORS_ALLOWED_ORIGINS", origins)
        with pytest.raises(ValidationError):
            Settings(_env_file=None)


def test_legacy_origin_variable_and_csv_are_supported(monkeypatch):
    monkeypatch.delenv("CORS_ALLOWED_ORIGINS")
    monkeypatch.setenv("RESUME_ALLOWED_ORIGINS", "http://localhost:3000, https://example.com")
    assert Settings(_env_file=None).cors_allowed_origins == ["http://localhost:3000", "https://example.com"]


@pytest.mark.parametrize("url", ["http://example.com", "https://example.com/path", "https://user:secret@example.com",
                                 "https://example.com?key=private", "file:///private"])
def test_invalid_supabase_project_origin(url):
    with pytest.raises(ValidationError):
        Settings(supabase_url=url, _env_file=None)


def test_settings_read_auth_and_cors_from_dotenv(tmp_path, monkeypatch):
    for name in ("SUPABASE_URL", "CORS_ALLOWED_ORIGINS", "SUPABASE_JWT_AUDIENCE"):
        monkeypatch.delenv(name, raising=False)
    dotenv = tmp_path / ".env"
    dotenv.write_text('SUPABASE_URL=https://test.supabase.co\nSUPABASE_JWT_AUDIENCE=authenticated\n'
                      'CORS_ALLOWED_ORIGINS=["https://test.vercel.app"]\n')
    settings = Settings(_env_file=dotenv)
    assert settings.supabase_url == "https://test.supabase.co"
    assert settings.cors_allowed_origins == ["https://test.vercel.app"]
