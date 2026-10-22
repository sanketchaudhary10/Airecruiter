"""API/repository round trips without a cloud database or paid AI.

The compatibility database proves application wiring; the PostgreSQL suite
separately exercises migrations, JSONB, and database constraints.
"""
from unittest.mock import AsyncMock
from uuid import UUID

from app.features.jobs.router import get_jd_parser_service
from app.features.jobs.parser import JDParserService
from app.integrations.ai_provider import JobAIProvider
from resumes.test_resume_parser import pdf_bytes, SAMPLE


ALICE = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
BOB = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


def test_pdf_upload_parse_save_retry_retrieve_and_isolation(api, headers, tmp_path):
    data = pdf_bytes(SAMPLE.decode())
    files = {"file": ("resume.pdf", data, "application/pdf")}
    assert api.post("/resume-parser", files=files).status_code == 401
    saved = {}
    for owner in (ALICE, BOB):
        response = api.post("/resume-parser", files=files, headers=headers(owner))
        assert response.status_code == 201, response.text
        row = response.json()["resume"]
        saved[owner] = row
        assert row["document"]["candidate"]["full_name"] == "Jordan Taylor"
        assert row["document"]["source"]["stored_path"] == ""
        assert row["document"]["skills"] and row["document"]["experience"] and row["document"]["education"]
        duplicate = api.post("/resume-parser", files=files, headers=headers(owner))
        assert duplicate.status_code == 200
        assert duplicate.json() == {"created": False, "resume": row}
    assert saved[ALICE]["candidate_id"] != saved[BOB]["candidate_id"]
    for owner, other in ((ALICE, BOB), (BOB, ALICE)):
        for resource, field in (("resumes", "id"), ("candidates", "candidate_id")):
            path = f"/api/v1/database/{resource}/{saved[owner][field]}"
            assert api.get(path, headers=headers(owner)).status_code == 200
            assert api.get(path, headers=headers(other)).status_code == 404
            assert api.get(path).status_code == 401
    assert not list(tmp_path.iterdir())


def test_jd_parse_save_retrieve_keeps_new_jsonb_fields_and_s3_reference(api, headers, monkeypatch):
    provider = AsyncMock(spec=JobAIProvider)
    provider.extract_job.return_value = {
        "title": "Backend Engineer", "skillset": {"required": ["Python"]},
        "requirements": {"ambiguities": [
            {"field": "location", "statements": ["Location: Austin", "Location: Boston"]},
        ]},
    }
    provider.generate_linkedin_post.return_value = (
        "Example Labs is hiring a Backend Engineer.\nRequired: Python.\n"
        "Build APIs. Apply at https://example.com/jobs"
    )
    monkeypatch.setitem(api.app.dependency_overrides, get_jd_parser_service, lambda: JDParserService(provider))
    parsed = api.post("/ai-parser", headers=headers(ALICE), json={
        "raw_jd": "Backend Engineer. Python required. Location: Austin. Location: Boston.",
        "company": "Example Labs", "responsibilities": ["Build APIs"],
        "application_details": {"url": "https://example.com/jobs"},
    })
    assert parsed.status_code == 200, parsed.text
    payload = {**parsed.json(), "s3_key": "jobs/existing-foundation.json"}
    saved = api.post("/save-jd-db", headers=headers(ALICE), json=payload)
    assert saved.status_code == 201, saved.text
    row = saved.json()
    assert row["job"]["requirements"]["responsibilities"] == ["Build APIs"]
    assert row["job"]["requirements"]["application_details"]["url"] == "https://example.com/jobs"
    assert "location" in row["job"]["requirements"]["missing_fields"]
    assert row["job"]["requirements"]["ambiguities"]
    assert row["s3_key"] == payload["s3_key"]
    path = f"/jobs/{row['id']}"
    assert api.get(path, headers=headers(ALICE)).json() == row
    assert api.get(path, headers=headers(BOB)).status_code == 404
    provider.extract_job.assert_awaited_once()
    provider.generate_linkedin_post.assert_awaited_once()
