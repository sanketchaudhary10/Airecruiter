from fastapi import APIRouter, HTTPException, status, Depends

from app.features.jobs.schemas import (
    ParseJDRequest,
    ParseJDResponse,
    SavedJobResponse,
    SaveJDRequest,
)

from typing import Annotated
from uuid import UUID

from app.features.jobs.parser import JDParserService
from app.integrations.ai_provider import (
    AIProviderError,
    AIProviderUnavailableError,
    get_job_ai_provider,
)

from app.features.jobs.repository import (
    JobRepository,
    JobRepositoryError,
    JobRepositoryUnavailableError,
    PostgresJobRepository,
    UnconfiguredJobRepository,
)
from app.features.jobs.save_service import JobSaveService
from app.integrations.database import get_database
from app.core.auth import Recruiter, get_current_recruiter

router = APIRouter(tags=["jobs"], dependencies=[Depends(get_current_recruiter)])

def get_jd_parser_service() -> JDParserService:
    return JDParserService(get_job_ai_provider())

def get_job_repository(recruiter: Recruiter) -> JobRepository:
    database = get_database()
    if database is None:
        return UnconfiguredJobRepository()
    return PostgresJobRepository(database.sessions, recruiter.id)


def get_job_save_service(
    repository: Annotated[JobRepository, Depends(get_job_repository)],
) -> JobSaveService:
    return JobSaveService(repository)


@router.post(
    "/ai-parser",
    response_model=ParseJDResponse,
    responses={
        502: {"description": "Invalid AI response"},
        503: {"description": "AI provider unavailable"},
    },
)
async def parse_jd(
    payload: ParseJDRequest,
    service: Annotated[JDParserService, Depends(get_jd_parser_service)],
) -> ParseJDResponse:
    try:
        return await service.parse(payload)
    except AIProviderUnavailableError as exc:
        raise HTTPException(
            status_code=503, detail="AI provider is unavailable."
        ) from exc
    except AIProviderError as exc:
        raise HTTPException(
            status_code=502, detail="AI processing failed."
        ) from exc


@router.post(
    "/save-jd-db",
    response_model=SavedJobResponse,
    status_code=status.HTTP_201_CREATED,
    responses={
        500: {"description": "Job persistence failed"},
        503: {"description": "Job repository unavailable"},
    },
)
async def save_jd(
    payload: SaveJDRequest,
    service: Annotated[JobSaveService, Depends(get_job_save_service)],
) -> SavedJobResponse:
    try:
        return await service.save(payload)
    except JobRepositoryUnavailableError as exc:
        raise HTTPException(
            status_code=503, detail="Job repository is unavailable."
        ) from exc
    except JobRepositoryError as exc:
        raise HTTPException(
            status_code=500, detail="Job persistence failed."
        ) from exc


@router.get(
    "/jobs/{job_id}",
    response_model=SavedJobResponse,
    responses={
        404: {"description": "Job not found"},
        500: {"description": "Job retrieval failed"},
        503: {"description": "Job repository unavailable"},
    },
)
async def get_job(
    job_id: UUID,
    repository: Annotated[JobRepository, Depends(get_job_repository)],
) -> SavedJobResponse:
    try:
        record = await repository.get_by_id(job_id)
    except JobRepositoryUnavailableError as exc:
        raise HTTPException(
            status_code=503, detail="Job repository is unavailable."
        ) from exc
    except JobRepositoryError as exc:
        raise HTTPException(
            status_code=500, detail="Job retrieval failed."
        ) from exc
    if record is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return record
