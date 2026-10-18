from auth_helpers import authenticated_app
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.main import app

from unittest.mock import AsyncMock

from app.features.jobs.parser import JDParserService
from app.features.jobs.router import get_jd_parser_service
from app.integrations.ai_provider import (
    AIProviderUnavailableError,
    InvalidAIResponseError,
    JobAIProvider,
)

from datetime import UTC, datetime
from uuid import uuid4

from app.features.jobs.repository import (
    JobRepository,
    JobRepositoryError,
    JobRepositoryUnavailableError,
)
from app.features.jobs.router import get_job_save_service
from app.features.jobs.save_service import JobSaveService
from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest

@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(authenticated_app(app)) as test_client:
        yield test_client


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"skills": [" "]},
        {"raw_jd": "Hiring a Python developer.", "unexpected": True},
    ],
)
def test_parse_rejects_invalid_input(
    client: TestClient, payload: dict[str, object]
) -> None:
    response = client.post("/ai-parser", json=payload)
    assert response.status_code == 422


def test_save_rejects_reversed_experience(client: TestClient) -> None:
    response = client.post(
        "/save-jd-db",
        json={
            "job": {
                "requirements": {
                    "experience": {"min_years": 5, "max_years": 2}
                }
            },
            "linkedin_post": "Hiring a Python developer.",
            "raw_input": {"raw_jd": "Hiring a Python developer."},
        },
    )
    assert response.status_code == 422
    assert any(
        error["loc"] == ["body", "job", "requirements", "experience"]
        for error in response.json()["detail"]
    )

@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    mock = AsyncMock(spec=JobAIProvider)
    mock.extract_job.return_value = {"title": "Python Developer"}
    mock.generate_linkedin_post.return_value = "Hiring Python developers."
    monkeypatch.setitem(
        app.dependency_overrides,
        get_jd_parser_service,
        lambda: JDParserService(mock),
    )
    return mock


def test_parse_success(client: TestClient, provider: AsyncMock) -> None:
    response = client.post("/ai-parser", json={"raw_jd": "Hiring Python developers."})
    assert response.status_code == 200
    data = response.json()
    assert data["job"]["title"] == "Python Developer"
    assert data["linkedin_post"] == "Hiring Python developers."
    assert data["raw_input"]["raw_jd"] == "Hiring Python developers."
    provider.generate_linkedin_post.assert_awaited_once()


@pytest.mark.parametrize(
    "error, expected_status",
    [
        (TimeoutError("Private diagnostic"), 503),
        (AIProviderUnavailableError("Private diagnostic"), 503),
        (InvalidAIResponseError("Private diagnostic"), 502),
    ],
)
def test_parse_provider_failure(
    client: TestClient, provider: AsyncMock,
    error: Exception, expected_status: int,
) -> None:
    provider.extract_job.side_effect = error
    response = client.post("/ai-parser", json={"raw_jd": "Hiring Python developers."})
    assert response.status_code == expected_status
    assert "Private diagnostic" not in response.text
    provider.generate_linkedin_post.assert_not_awaited()


def test_parse_without_configured_provider(client: TestClient) -> None:
    response = client.post("/ai-parser", json={"raw_jd": "Hiring Python developers."})
    assert response.status_code == 503


@pytest.mark.parametrize(
    "post, error, expected_status",
    [
        (" ", None, 502),
        ({"text": "Hiring"}, None, 502),
        (None, TimeoutError("Private diagnostic"), 503),
        (None, AIProviderUnavailableError("Private diagnostic"), 503),
        (None, InvalidAIResponseError("Private diagnostic"), 502),
    ],
)
def test_post_generation_failure_returns_no_partial_parse(
    client: TestClient, provider: AsyncMock,
    post: object, error: Exception | None, expected_status: int,
) -> None:
    provider.generate_linkedin_post.return_value = post
    provider.generate_linkedin_post.side_effect = error
    response = client.post("/ai-parser", json={"raw_jd": "Hiring Python developers."})
    assert response.status_code == expected_status
    assert set(response.json()) == {"detail"}
    assert "Private diagnostic" not in response.text
    provider.extract_job.assert_awaited_once()
    provider.generate_linkedin_post.assert_awaited_once()

@pytest.mark.parametrize(
    "error, expected_status",
    [
        (None, 201),
        (TimeoutError("Private diagnostic"), 503),
        (JobRepositoryUnavailableError("Private diagnostic"), 503),
        (JobRepositoryError("Private diagnostic"), 500),
    ],
)
def test_save_response(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
    error: Exception | None, expected_status: int,
) -> None:
    payload = {
        "job": {"title": "Python Developer"},
        "linkedin_post": "Hiring Python developers.",
        "raw_input": {"raw_jd": "Hiring Python developers."},
    }
    save_request = SaveJDRequest.model_validate(payload)
    repository = AsyncMock(spec=JobRepository)
    if error is None:
        expected = SavedJobResponse(
            **save_request.model_dump(),
            id=uuid4(),
            created_at=datetime.now(UTC),
        )
        repository.save.return_value = expected
    else:
        repository.save.side_effect = error
    monkeypatch.setitem(
        app.dependency_overrides,
        get_job_save_service,
        lambda: JobSaveService(repository),
    )
    response = client.post("/save-jd-db", json=payload)
    assert response.status_code == expected_status
    assert "Private diagnostic" not in response.text
    repository.save.assert_awaited_once()
    assert repository.save.await_args.args[0] == save_request
    if error is None:
        assert response.json() == expected.model_dump(mode="json")


def test_save_without_configured_repository(client: TestClient) -> None:
    response = client.post("/save-jd-db", json={
        "job": {"title": "Python Developer"},
        "linkedin_post": "Hiring Python developers.",
        "raw_input": {"raw_jd": "Hiring Python developers."},
    })
    assert response.status_code == 503
