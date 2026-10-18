from fastapi import APIRouter

from app.core.auth import CurrentRecruiter, Recruiter

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/me", response_model=CurrentRecruiter)
def get_me(recruiter: Recruiter) -> CurrentRecruiter:
    return recruiter
