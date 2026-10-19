from auth_helpers import authenticated_app, TEST_OWNER
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.features.jobs.repository import PostgresJobRepository
from app.features.jobs.router import get_job_repository
from app.integrations.ai_provider import OpenAIJobAIProvider
from app.integrations.database import Database
from app.main import app


pytestmark = pytest.mark.integration


def test_http_adapter_parse_save_retrieve(
    database: Database, monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[httpx.Request] = []
    raw_input = {"raw_jd": "Developer. Python required; SQL preferred. At least 2 years."}
    extracted = {
        "title": "Developer",
        "skillset": {"required": ["Python"], "preferred": ["SQL"]},
        "requirements": {"experience": {"min_years": 2, "text": "At least 2 years"}},
    }
    post = "Hiring a Developer. Required: Python. Preferred: SQL. At least 2 years."

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        text = json.dumps(extracted) if len(seen) == 1 else post
        return httpx.Response(200, json={
            "status": "completed", "output": [{
                "type": "message", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": text}],
            }],
        })

    provider = OpenAIJobAIProvider(Settings(
        ai_provider="openai", ai_model="gpt-6-astra",
        openai_api_key="synthetic-test-key", _env_file=None,
    ), transport=httpx.MockTransport(handle))
    monkeypatch.setattr("app.features.jobs.router.get_job_ai_provider", lambda: provider)
    monkeypatch.setitem(
        app.dependency_overrides, get_job_repository,
        lambda: PostgresJobRepository(database.sessions, TEST_OWNER),
    )
    with TestClient(authenticated_app(app)) as client:
        parsed = client.post("/ai-parser", json=raw_input)
        assert parsed.status_code == 200
        saved = client.post("/save-jd-db", json=parsed.json())
        assert saved.status_code == 201
        record = saved.json()
        retrieved = client.get(f"/jobs/{record['id']}")
        assert retrieved.status_code == 200
        assert retrieved.json() == record
    assert len(seen) == 2
    assert record["linkedin_post"] == post
    assert record["raw_input"] == parsed.json()["raw_input"]
    assert record["job"] == parsed.json()["job"]
    assert record["job"]["requirements"]["experience"]["max_years"] is None
    assert record["s3_key"] is None
