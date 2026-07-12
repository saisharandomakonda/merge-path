"""Operational health endpoint for the dashboard and daily monitor."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import User
from app.db.session import get_db
from app.services.operations_health import build_operations_health

router = APIRouter()


@router.get("/operations/health")
def operations_health(
    db: Session = Depends(get_db),  # noqa: B008
    user: User = Depends(current_user),  # noqa: B008
) -> dict:
    return build_operations_health(db)
