from fastapi import APIRouter, HTTPException
from sqlalchemy.exc import SQLAlchemyError

from app.features.health.service import database_is_ready
from app.integrations.database import get_database


router = APIRouter(tags=["health"])


@router.get("/ready", responses={503: {"description": "Service is not ready"}})
def ready() -> dict[str, str]:
    try:
        is_ready = database_is_ready(get_database())
    except SQLAlchemyError:
        is_ready = False
    if not is_ready:
        raise HTTPException(503, "Service is not ready.")
    return {"status": "ready"}
