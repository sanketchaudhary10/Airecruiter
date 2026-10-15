from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.features.jobs.router import router as jobs_router
from app.integrations.database import get_database


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    database = get_database()
    try:
        yield
    finally:
        if database is not None:
            database.dispose()


app = FastAPI(title="AI Recruiter API", version="0.1.0", lifespan=lifespan)
app.include_router(jobs_router)
