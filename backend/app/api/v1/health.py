"""Health and database readiness endpoint."""

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from backend.app.api.deps import get_db, get_settings
from backend.app.core.config import Settings
from backend.app.schemas.api import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/health", response_model=HealthResponse)
def health_check(
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
) -> HealthResponse:
    try:
        db.execute(text("SELECT 1"))
        db_status = "connected"
        overall = "ok"
    except SQLAlchemyError:
        db_status = "unavailable"
        overall = "degraded"
    return HealthResponse(
        status=overall, version=settings.app_version, database=db_status
    )
