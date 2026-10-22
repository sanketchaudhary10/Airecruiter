"""Backend-only candidate/resume persistence endpoints, separate from the local UI."""
from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, Response, Request
from pathlib import PureWindowsPath
from fastapi.concurrency import run_in_threadpool
from app.core.config import get_settings
from app.core.auth import Recruiter, get_current_recruiter
from app.integrations.database import get_database
from .api import check_body_size
from .documents import DocumentError, MAX_BYTES
from .service import parse_document
from .storage import LocalResumeStore, StoreBusy
from .repository import PostgresResumeRepository, ResumeDatabaseUnavailable, candidate_email
from .database_contracts import DatabaseUploadResponse, SavedResume, SavedCandidate
from .upload import MemoryUploadRoute

def get_resume_repository(recruiter: Recruiter):
    database = get_database()
    if database is None:
        raise HTTPException(503, 'Configure DATABASE_URL before saving candidate details.')
    return PostgresResumeRepository(database.sessions, recruiter.id)


def create_database_router(*, store=None):
    router = APIRouter(tags=['candidate database'], route_class=MemoryUploadRoute,
                       dependencies=[Depends(get_current_recruiter), Depends(check_body_size)])
    store = store if store is not None else LocalResumeStore(get_settings().resume_data_dir)

    def save_local(record, data, owner_id):
        owned_store = store.for_owner(owner_id)
        with owned_store.lock(record.id):
            existing = owned_store.get(record.id)
            if existing is not None:
                # Retain the exact saved version and its local-original reference.
                if existing.schema_version == record.schema_version:
                    return existing
                record.source.stored_path = existing.source.stored_path
                return record
            owned_store.save(record, data)
            return record

    @router.post('/resume-parser', response_model=DatabaseUploadResponse,
                 responses={201: {'model': DatabaseUploadResponse}})
    @router.post('/api/v1/database/resumes', response_model=DatabaseUploadResponse,
                 responses={201: {'model': DatabaseUploadResponse}})
    async def save_resume(response: Response, request: Request, recruiter: Recruiter, file: UploadFile = File(...),
                          candidate_email_override: str | None = Form(None, alias='candidate_email'),
                          repository=Depends(get_resume_repository)):
        """Save a complete parser JSON version. Retry of same candidate/file returns 200.

        PDFs are processed in memory; only extracted JSON enters PostgreSQL.
        The existing TXT/DOCX upload route retains its local storage behavior.
        """
        try:
            data = await file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise HTTPException(413, 'Resume exceeds 10 MB.')
            is_pdf = PureWindowsPath(file.filename or '').suffix.lower() == '.pdf'
            if request.url.path.endswith('/resume-parser') and not is_pdf:
                raise HTTPException(422, {'code': 'unsupported_format', 'message': 'Upload a PDF resume.'})
            media_type = (file.content_type or 'application/octet-stream').split(';', 1)[0].strip().lower()
            if is_pdf and media_type not in {'application/pdf', 'application/octet-stream'}:
                raise HTTPException(422, {'code': 'invalid_pdf_type', 'message': 'Upload a PDF with a PDF content type.'})
            record = await run_in_threadpool(parse_document, data, file.filename or '')
            if is_pdf and not record.raw_text.strip():
                raise HTTPException(422, {'code': 'no_readable_text', 'message': 'Upload a text-based PDF; scanned resumes require OCR.'})
            email = candidate_email(record, candidate_email_override)
            if not is_pdf:
                record = await run_in_threadpool(save_local, record, data, recruiter.id)
            saved, created = await run_in_threadpool(repository.save, record, email)
            # Use the declared response model, just like GET, including timestamps.
            response.status_code = 201 if created else 200
            return {'created': created, 'resume': saved}
        except ResumeDatabaseUnavailable:
            raise HTTPException(503, 'Resume database is unavailable; retry after checking configuration and migrations.') from None
        except StoreBusy:
            raise HTTPException(409, 'Local resume storage is busy; retry.') from None
        except DocumentError as exc:
            raise HTTPException(422, {'code': exc.code, 'message': str(exc)}) from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        except OSError:
            raise HTTPException(503, 'Local resume storage is unavailable.') from None
        finally:
            await file.close()

    @router.get('/api/v1/database/resumes/{resume_id}', response_model=SavedResume)
    def get_resume(resume_id: UUID, repository=Depends(get_resume_repository)):
        try:
            row = repository.get_resume(resume_id)
        except ResumeDatabaseUnavailable:
            raise HTTPException(503, 'Resume database is unavailable.') from None
        if row is None:
            raise HTTPException(404, 'Resume not found.')
        return row

    @router.get('/api/v1/database/candidates/{candidate_id}', response_model=SavedCandidate)
    def get_candidate(candidate_id: UUID, repository=Depends(get_resume_repository)):
        try:
            row = repository.get_candidate(candidate_id)
        except ResumeDatabaseUnavailable:
            raise HTTPException(503, 'Resume database is unavailable.') from None
        if row is None:
            raise HTTPException(404, 'Candidate not found.')
        return row

    return router
