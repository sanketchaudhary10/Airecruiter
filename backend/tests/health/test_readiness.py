import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, ProgrammingError, TimeoutError

from app.features.resumes.api import create_app as create_resume_app
from app.main import create_app


def test_unconfigured_readiness_is_public_and_liveness_is_independent():
    with TestClient(create_app()) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Service is not ready."}
        assert "www-authenticate" not in response.headers
        assert client.get("/resumes/health").status_code == 200
        assert client.get("/jobs/00000000-0000-0000-0000-000000000000").status_code == 401
        assert not client.get("/openapi.json").json()["paths"]["/ready"]["get"].get("security")


@pytest.mark.parametrize("error", [
    OperationalError("private SQL", {}, Exception("private credentials")),
    ProgrammingError("private SQL", {}, Exception("private permissions")),
    TimeoutError("private pool diagnostics"),
])
def test_database_acquisition_errors_are_sanitized(error, monkeypatch):
    def unavailable():
        raise error

    monkeypatch.setattr("app.features.health.router.get_database", unavailable)
    with TestClient(create_app()) as client:
        response = client.get("/ready")
        assert response.status_code == 503
        assert response.json() == {"detail": "Service is not ready."}
        assert client.get("/resumes/health").status_code == 200


def test_readiness_is_not_added_to_standalone_parser():
    with TestClient(create_resume_app()) as client:
        assert client.get("/ready").status_code == 404
        assert client.get("/health").status_code == 200
