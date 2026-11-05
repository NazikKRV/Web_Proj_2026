from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlmodel import Session
from app.core.config import settings
from app.db import get_session

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health_check(session: Session = Depends(get_session)) -> dict[str, str]:
    db_status = "disconnected"
    try:
        session.exec(text("SELECT 1"))
        db_status = "connected"
    except Exception:
        db_status = "disconnected"

    return {
        "status": "ok" if db_status == "connected" else "degraded",
        "db": db_status,
        "instance": settings.INSTANCE_NAME,
    }
