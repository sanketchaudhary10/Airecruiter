"""Real PostgreSQL POC flows; only disposable local databases are used."""
from pathlib import Path
from uuid import UUID, uuid4
from unittest.mock import AsyncMock

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from auth_helpers import authenticated_app, TEST_OWNER
from app.main import create_app
from app.features.resumes.repository import PostgresResumeRepository
from app.features.resumes.database_api import get_resume_repository
from app.features.resumes.storage import LocalResumeStore
from app.features.resumes.tables import candidates, resumes
from app.features.jobs.repository import PostgresJobRepository
from app.features.jobs.router import get_job_repository, get_jd_parser_service
from app.features.jobs.parser import JDParserService
from app.integrations.ai_provider import JobAIProvider
from resumes.test_resume_parser import SAMPLE, pdf_bytes


pytestmark = pytest.mark.integration


def test_pdf_upload_parse_save_retrieve_without_original(database, tmp_path):
    config = Config(str(Path(__file__).resolve().parents[2] / "resume-alembic.ini"))
    with database.engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
    app = create_app(resume_store=LocalResumeStore(tmp_path))
    app.dependency_overrides[get_resume_repository] = lambda: PostgresResumeRepository(database.sessions, TEST_OWNER)
    files = {"file": ("resume.pdf", pdf_bytes(SAMPLE.decode()), "application/pdf")}
    with TestClient(authenticated_app(app)) as client:
        first = client.post("/resume-parser", files=files)
        assert first.status_code == 201, first.text
        row = first.json()["resume"]
        assert row["document"]["candidate"]["full_name"] == "Jordan Taylor"
        assert row["document"]["source"]["stored_path"] == ""
        assert row["document"]["skills"] and row["document"]["experience"] and row["document"]["education"]
        retry = client.post("/resume-parser", files=files)
        assert retry.status_code == 200
        assert retry.json() == {"created": False, "resume": row}
        assert client.get(f"/api/v1/database/resumes/{row['id']}").json() == row
        assert client.get(f"/api/v1/database/candidates/{row['candidate_id']}").status_code == 200
    assert PostgresResumeRepository(database.sessions, uuid4()).get_resume(UUID(row["id"])) is None
    with database.engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(candidates)) == 1
        assert connection.scalar(select(func.count()).select_from(resumes)) == 1
    assert not list(tmp_path.iterdir())


def test_extended_jd_fields_parse_save_retrieve(database, tmp_path):
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = {"title": "Developer"}
    provider.generate_linkedin_post.return_value = "Hiring a Developer. Build APIs. Apply at https://example.com/jobs"
    app = create_app(resume_store=LocalResumeStore(tmp_path))
    app.dependency_overrides[get_job_repository] = lambda: PostgresJobRepository(database.sessions, TEST_OWNER)
    app.dependency_overrides[get_jd_parser_service] = lambda: JDParserService(provider)
    with TestClient(authenticated_app(app)) as client:
        parsed = client.post("/ai-parser", json={
            "title": "Developer", "responsibilities": ["Build APIs"],
            "application_details": {"url": "https://example.com/jobs"},
        })
        assert parsed.status_code == 200, parsed.text
        saved = client.post("/save-jd-db", json={**parsed.json(), "s3_key": "jobs/existing.json"})
        assert saved.status_code == 201
        row = saved.json()
        assert row["job"]["requirements"]["responsibilities"] == ["Build APIs"]
        assert row["job"]["requirements"]["missing_fields"]
        assert row["s3_key"] == "jobs/existing.json"
        assert client.get(f"/jobs/{row['id']}").json() == row
