"""PDF POC path: bounded in-memory processing and extracted-data persistence."""
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from io import BytesIO

from auth_helpers import authenticated_app
from app.main import create_app
from app.features.resumes.database_api import get_resume_repository
from app.features.resumes.documents import MAX_BYTES, MAX_PAGES
from app.features.resumes.repository import ResumeDatabaseUnavailable
from app.features.resumes.storage import LocalResumeStore
from test_resume_parser import pdf_bytes, SAMPLE
from test_database_api import saved_row


@pytest.fixture
def upload_client(tmp_path):
    app = create_app(resume_store=LocalResumeStore(tmp_path))
    repository = Mock()
    repository.save.return_value = (saved_row(), True)
    app.dependency_overrides[get_resume_repository] = lambda: repository
    with TestClient(authenticated_app(app)) as client:
        yield client, repository, tmp_path


def upload(client, data, *, filename="resume.pdf", content_type="application/pdf", path="/resume-parser"):
    return client.post(path, files={"file": (filename, data, content_type)})


def test_pdf_upload_extracts_fields_and_never_writes_files(upload_client):
    client, repository, root = upload_client
    result = upload(client, pdf_bytes(SAMPLE.decode()))
    assert result.status_code == 201, result.text
    record, email = repository.save.call_args.args
    assert email == "jordan.taylor@example.com"
    assert record.candidate.full_name == "Jordan Taylor"
    assert "Python" in [skill.name for skill in record.skills]
    assert record.experience and record.education
    assert record.source.format == "pdf" and record.source.stored_path == ""
    assert record.parsing.engine == "local_rules"
    assert not list(root.iterdir())


@pytest.mark.parametrize("data,filename,content_type,code", [
    (b"", "resume.pdf", "application/pdf", 422),
    (b"not a PDF", "resume.pdf", "application/pdf", 422),
    (b"%PDF-1.7 broken", "resume.pdf", "application/pdf", 422),
    (SAMPLE, "resume.txt", "text/plain", 422),
    (pdf_bytes("Candidate resume"), "resume.pdf", "image/png", 422),
    (pdf_bytes(encrypted=True), "resume.pdf", "application/pdf", 422),
    (pdf_bytes(), "resume.pdf", "application/pdf", 422),
    (b"x" * (MAX_BYTES + 1), "resume.pdf", "application/pdf", 413),
], ids=["empty", "wrong-signature", "corrupt", "wrong-extension", "wrong-mime", "encrypted", "scanned", "oversized"])
def test_invalid_uploads_do_not_save(upload_client, data, filename, content_type, code):
    client, repository, root = upload_client
    assert upload(client, data, filename=filename, content_type=content_type).status_code == code
    repository.save.assert_not_called()
    assert not list(root.iterdir())


def test_page_limit_is_enforced(upload_client):
    writer = PdfWriter()
    for _ in range(MAX_PAGES + 1):
        writer.add_blank_page(width=612, height=792)
    output = BytesIO()
    writer.write(output)
    client, repository, _ = upload_client
    result = upload(client, output.getvalue())
    assert result.status_code == 422
    assert result.json()["detail"]["code"] == "too_many_pages"
    repository.save.assert_not_called()


def test_large_pdf_never_rolls_upload_buffer_onto_disk(upload_client, monkeypatch):
    def reject_rollover(*args, **kwargs):
        raise AssertionError("PDF bytes must remain in memory")
    monkeypatch.setattr("tempfile.SpooledTemporaryFile.rollover", reject_rollover)
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(BytesIO(pdf_bytes(SAMPLE.decode()))))
    writer.add_metadata({"/Padding": "x" * (2 * 1024 * 1024)})
    output = BytesIO()
    writer.write(output)
    data = output.getvalue()
    client, _, root = upload_client
    assert upload(client, data).status_code == 201
    assert not list(root.iterdir())


def test_streaming_upload_without_content_length_is_bounded(upload_client):
    client, repository, root = upload_client
    chunks = iter([b'--poc\r\nContent-Disposition: form-data; name="file"; filename="resume.pdf"\r\n\r\n',
                   b"x" * (MAX_BYTES + 128 * 1024 + 1), b"\r\n--poc--\r\n"])
    response = client.post("/resume-parser", content=chunks, headers={"content-type": "multipart/form-data; boundary=poc"})
    assert response.status_code == 413
    repository.save.assert_not_called()
    assert not list(root.iterdir())


def test_multiple_files_and_malformed_multipart_are_rejected(upload_client):
    client, repository, _ = upload_client
    response = client.post("/resume-parser", files=[("file", ("a.pdf", b"bad")), ("file", ("b.pdf", b"bad"))])
    assert response.status_code == 400
    assert client.post("/resume-parser", content=b"bad", headers={"content-type": "multipart/form-data"}).status_code == 400
    repository.save.assert_not_called()


def test_database_failure_is_sanitized_and_does_not_retain_pdf(upload_client):
    client, repository, root = upload_client
    repository.save.side_effect = ResumeDatabaseUnavailable("private credentials")
    response = upload(client, pdf_bytes(SAMPLE.decode()))
    assert response.status_code == 503
    assert "private" not in response.text
    assert not list(root.iterdir())


@pytest.mark.parametrize("path", ["/api/v1/database/resumes", "/resumes", "/api/v1/parse?persist=true"])
def test_existing_pdf_upload_paths_do_not_store_originals(upload_client, path):
    client, _, root = upload_client
    response = upload(client, pdf_bytes(SAMPLE.decode()), path=path)
    assert response.status_code == 201, response.text
    assert not list(root.rglob("*.pdf"))
    assert not list(root.rglob("originals/*"))


def test_missing_email_needs_explicit_identity_instead_of_invention(upload_client):
    client, repository, _ = upload_client
    data = pdf_bytes("Jordan Taylor\nSkills\nPython, SQL")
    assert upload(client, data).status_code == 422
    repository.save.assert_not_called()
    response = client.post("/resume-parser", files={"file": ("resume.pdf", data, "application/pdf")},
                           data={"candidate_email": "jordan@example.com"})
    assert response.status_code == 201
    assert repository.save.call_args.args[1] == "jordan@example.com"
