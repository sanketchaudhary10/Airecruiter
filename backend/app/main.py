from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.features.jobs.router import router as jobs_router
from app.integrations.database import get_database
from app.features.resumes.api import create_router as create_resume_router
from app.features.resumes.database_api import create_database_router
from app.core.config import get_settings
from app.core.cors import configure_cors
from app.features.auth.router import router as auth_router
from app.features.health.router import router as health_router


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    database = get_database()
    try:
        yield
    finally:
        if database is not None:
            database.dispose()


def create_app(*, resume_store=None) -> FastAPI:
    application = FastAPI(title="AI Recruiter API", version="0.1.0", lifespan=lifespan)
    configure_cors(application)
    application.include_router(health_router)
    application.include_router(auth_router)
    application.include_router(jobs_router)
    application.include_router(create_resume_router(data_dir=get_settings().resume_data_dir, store=resume_store))
    application.include_router(create_database_router(store=resume_store))
    return application


app = create_app()
