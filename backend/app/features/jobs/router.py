from fastapi import APIRouter, HTTPException, status, Depends

from app.features.jobs.schemas import (
    ParseJDRequest,
    ParseJDResponse,
    SavedJobResponse,
    SaveJDRequest,
)

from typing import Annotated

from app.features.jobs.parser import JDParserService
from app.integrations.ai_provider import (
    AIProviderError,
    AIProviderUnavailableError,
    UnconfiguredJobAIProvider,
)

from app.features.jobs.repository import (
    JobRepositoryError,
    JobRepositoryUnavailableError,
    UnconfiguredJobRepository,
)
from app.features.jobs.save_service import JobSaveService

router = APIRouter(tags=["jobs"])

def get_jd_parser_service() -> JDParserService:
    return JDParserService(UnconfiguredJobAIProvider())

def get_job_save_service() -> JobSaveService:
    return JobSaveService(UnconfiguredJobRepository())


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