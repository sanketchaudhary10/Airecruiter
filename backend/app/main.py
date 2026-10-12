from fastapi import FastAPI

from app.features.jobs.router import router as jobs_router

app = FastAPI(title="AI Recruiter API", version="0.1.0")
app.include_router(jobs_router)