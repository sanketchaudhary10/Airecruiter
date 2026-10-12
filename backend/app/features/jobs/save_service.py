from app.features.jobs.repository import (
    JobRepository,
    JobRepositoryUnavailableError,
)
from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest


class JobSaveService:
    def __init__(self, repository: JobRepository) -> None:
        self._repository = repository

    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        try:
            return await self._repository.save(
                request.model_copy(deep=True)
            )
        except TimeoutError as exc:
            raise JobRepositoryUnavailableError(
                "Job persistence timed out."
            ) from exc