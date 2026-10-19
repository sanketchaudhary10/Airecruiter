from typing import Protocol
from uuid import UUID, uuid4

from pydantic import ValidationError
from sqlalchemy import insert, select
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import (
    DisconnectionError,
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
    TimeoutError as PoolTimeoutError,
)
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app.features.jobs.schemas import SavedJobResponse, SaveJDRequest
from app.features.jobs.table import jobs


class JobRepositoryError(Exception):
    """Base error for job-persistence operations."""


class JobRepositoryUnavailableError(JobRepositoryError):
    """The repository is unconfigured or temporarily unavailable."""


class JobRepository(Protocol):
    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        """Return the stored record only after the transaction commits."""
        ...

    async def get_by_id(self, job_id: UUID) -> SavedJobResponse | None:
        """Return a stored job, or None when the ID does not exist."""
        ...


class UnconfiguredJobRepository:
    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        raise JobRepositoryUnavailableError(
            "Job persistence is not configured."
        )

    async def get_by_id(self, job_id: UUID) -> SavedJobResponse | None:
        raise JobRepositoryUnavailableError("Job persistence is not configured.")


class PostgresJobRepository:
    def __init__(self, sessions: sessionmaker[Session], owner_id: UUID) -> None:
        if not isinstance(owner_id, UUID):
            raise ValueError("A verified recruiter UUID is required.")
        self._sessions = sessions
        self._owner_id = owner_id

    async def save(self, request: SaveJDRequest) -> SavedJobResponse:
        return await run_in_threadpool(self._save, request)

    async def get_by_id(self, job_id: UUID) -> SavedJobResponse | None:
        return await run_in_threadpool(self._get_by_id, job_id)

    def _save(self, request: SaveJDRequest) -> SavedJobResponse:
        values = request.job.model_dump(mode="json")
        values.update(
            id=uuid4(),
            owner_id=self._owner_id,
            linkedin_post=request.linkedin_post,
            raw_input=request.raw_input.model_dump(mode="json"),
            s3_key=request.s3_key,
        )
        try:
            # The session and transaction stay inside the worker thread.
            with self._sessions() as session, session.begin():
                row = session.execute(
                    insert(jobs).values(**values).returning(jobs)
                ).mappings().one()
                return _saved_response(row)
        except (OperationalError, InterfaceError, DisconnectionError, PoolTimeoutError) as exc:
            raise JobRepositoryUnavailableError("Job database is unavailable.") from exc
        except (SQLAlchemyError, ValidationError) as exc:
            raise JobRepositoryError("Failed to save the job record.") from exc

    def _get_by_id(self, job_id: UUID) -> SavedJobResponse | None:
        try:
            with self._sessions() as session:
                row = session.execute(
                    select(jobs).where(jobs.c.id == job_id, jobs.c.owner_id == self._owner_id)
                ).mappings().one_or_none()
                return None if row is None else _saved_response(row)
        except (OperationalError, InterfaceError, DisconnectionError, PoolTimeoutError) as exc:
            raise JobRepositoryUnavailableError("Job database is unavailable.") from exc
        except (SQLAlchemyError, ValidationError) as exc:
            raise JobRepositoryError("Failed to retrieve the job record.") from exc


def _saved_response(row: RowMapping) -> SavedJobResponse:
    return SavedJobResponse.model_validate({
        "job": {
            "title": row["title"],
            "skillset": row["skillset"],
            "requirements": row["requirements"],
            "company": row["company"],
            "location": row["location"],
            "metadata": row["metadata"],
        },
        "linkedin_post": row["linkedin_post"],
        "raw_input": row["raw_input"],
        "s3_key": row["s3_key"],
        "id": row["id"],
        "created_at": row["created_at"],
    })
