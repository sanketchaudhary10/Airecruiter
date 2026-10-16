"""Backend-only candidate/resume persistence endpoints, separate from the local UI."""
from secrets import compare_digest
from uuid import UUID
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from fastapi.concurrency import run_in_threadpool
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from app.core.config import get_settings
from app.integrations.database import get_database
from .api import check_body_size
from .documents import DocumentError, MAX_BYTES
from .service import parse_document
from .storage import LocalResumeStore, StoreBusy
from .repository import PostgresResumeRepository, ResumeDatabaseUnavailable, candidate_email
from .database_settings import ResumeDatabaseSettings
from .database_contracts import DatabaseUploadResponse, SavedResume, SavedCandidate

bearer = HTTPBearer(auto_error=False)


def require_resume_token(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    configured = ResumeDatabaseSettings().resume_api_token
    token = configured.get_secret_value() if configured else ''
    if not token.strip():
        raise HTTPException(503, 'Configure RESUME_API_TOKEN before using database resume endpoints.')
    if credentials is None or not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(401, 'Invalid resume API token.', headers={'WWW-Authenticate': 'Bearer'})


def get_resume_repository():
    database = get_database()
    if database is None:
        raise HTTPException(503, 'Configure DATABASE_URL before saving candidate details.')
    return PostgresResumeRepository(database.sessions)


def create_database_router(*, store=None):
    router = APIRouter(prefix='/api/v1/database', tags=['candidate database'],
                       dependencies=[Depends(require_resume_token), Depends(check_body_size)])
    store = store if store is not None else LocalResumeStore(get_settings().resume_data_dir)

    def save_local(record, data):
        with store.lock(record.id):
            existing = store.get(record.id)
            if existing is not None:
                # Retain the exact saved version and its local-original reference.
                if existing.schema_version == record.schema_version:
                    return existing
                record.source.stored_path = existing.source.stored_path
                return record
            store.save(record, data)
            return record

    @router.post('/resumes', response_model=DatabaseUploadResponse,
                 responses={201: {'model': DatabaseUploadResponse}})
    async def save_resume(file: UploadFile = File(...),
                          candidate_email_override: str | None = Form(None, alias='candidate_email'),
                          repository=Depends(get_resume_repository)):
        """Save a complete parser JSON version. Retry of same candidate/file returns 200.

        Original bytes stay in RESUME_DATA_DIR; full JSON enters PostgreSQL.
        If the database fails, the local copy is retained for retry.
        """
        try:
            data = await file.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise HTTPException(413, 'Resume exceeds 10 MB.')
            record = await run_in_threadpool(parse_document, data, file.filename or '')
            email = candidate_email(record, candidate_email_override)
            record = await run_in_threadpool(save_local, record, data)
            saved, created = await run_in_threadpool(repository.save, record, email)
            return JSONResponse(status_code=201 if created else 200,
                                content=jsonable_encoder({'created': created, 'resume': saved}))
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

    @router.get('/resumes/{resume_id}', response_model=SavedResume)
    def get_resume(resume_id: UUID, repository=Depends(get_resume_repository)):
        try:
            row = repository.get_resume(resume_id)
        except ResumeDatabaseUnavailable:
            raise HTTPException(503, 'Resume database is unavailable.') from None
        if row is None:
            raise HTTPException(404, 'Resume not found.')
        return row

    @router.get('/candidates/{candidate_id}', response_model=SavedCandidate)
    def get_candidate(candidate_id: UUID, repository=Depends(get_resume_repository)):
        try:
            row = repository.get_candidate(candidate_id)
        except ResumeDatabaseUnavailable:
            raise HTTPException(503, 'Resume database is unavailable.') from None
        if row is None:
            raise HTTPException(404, 'Candidate not found.')
        return row

    return router
