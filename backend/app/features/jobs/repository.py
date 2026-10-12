from typing import Protocol

from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest


class JobRepositoryError(Exception):
    """Base error for job-persistence operations."""


class JobRepositoryUnavailableError(JobRepositoryError):
    """The repository is unconfigured or temporarily unavailable."""


class JobRepository(Protocol):
    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        """Return the stored record only after the transaction commits."""
        ...


class UnconfiguredJobRepository:
    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        raise JobRepositoryUnavailableError(
            "Job persistence is not configured."
        )