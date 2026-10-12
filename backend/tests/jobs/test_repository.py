import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest

from app.features.jobs.repository import (
    JobRepository,
    JobRepositoryUnavailableError,
)
from app.features.jobs.save_service import JobSaveService
from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest


class InMemoryJobRepository:
    def __init__(self) -> None:
        self.records: dict[UUID, SavedJobResponse] = {}
        self.received: SaveJDRequest | None = None

    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        self.received = request
        record = SavedJobResponse(
            **request.model_dump(),
            id=uuid4(),
            created_at=datetime.now(UTC),
        )
        self.records[record.id] = record
        return record


@pytest.fixture
def job_data() -> SaveJDRequest:
    return SaveJDRequest.model_validate({
        "job": {"title": "Python Developer"},
        "linkedin_post": "Hiring Python developers.",
        "raw_input": {"raw_jd": "Hiring Python developers."},
    })


def test_save_and_request_isolation(job_data: SaveJDRequest) -> None:
    repository = InMemoryJobRepository()
    record = asyncio.run(JobSaveService(repository).save(job_data))
    assert record.id in repository.records
    assert record.job == job_data.job
    assert record.linkedin_post == job_data.linkedin_post
    assert record.raw_input == job_data.raw_input
    assert record.created_at.utcoffset() is not None
    assert repository.received is not None
    assert repository.received is not job_data
    repository.received.job.title = "Changed by repository"
    assert job_data.job.title == "Python Developer"


@pytest.mark.parametrize(
    "error", [TimeoutError(), JobRepositoryUnavailableError("Offline")]
)
def test_save_failure(error: Exception, job_data: SaveJDRequest) -> None:
    repository = AsyncMock(spec=JobRepository)
    repository.save.side_effect = error
    with pytest.raises(JobRepositoryUnavailableError) as raised:
        asyncio.run(JobSaveService(repository).save(job_data))
    if isinstance(error, TimeoutError):
        assert raised.value.__cause__ is error
    else:
        assert raised.value is error