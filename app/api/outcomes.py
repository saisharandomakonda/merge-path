"""Read-only outcome observation and follow-through dashboard endpoints."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.db.models import User
from app.db.session import get_db
from app.services.outcome_observer import (
    build_outcome_dashboard,
    reconcile_follow_through_tasks,
    sync_outcome_observer_sync,
)

router = APIRouter()
DbDep = Annotated[Session, Depends(get_db)]
UserDep = Annotated[User, Depends(current_user)]


@router.get("/outcomes")
def outcomes_dashboard(
    db: DbDep,
    user: UserDep,
    days: int = Query(30, ge=0, le=3650),
) -> dict[str, Any]:
    """Return evidence-linked outcomes and current local follow-through work."""

    reconcile_follow_through_tasks(db)
    db.commit()
    return build_outcome_dashboard(db, user_id=user.id, days=days)


@router.get("/outcomes/corpus")
def outcomes_corpus(
    db: DbDep,
    user: UserDep,
    limit: int = Query(500, ge=1, le=2000),
) -> dict[str, Any]:
    """WP6: graded arcs of every posted comment (good / neutral / bad)."""

    from app.services.outcome_corpus import build_comment_corpus

    return build_comment_corpus(db, limit=limit)


@router.get("/outcomes/style-analysis")
def outcomes_style_analysis(
    db: DbDep,
    user: UserDep,
    limit: int = Query(500, ge=1, le=2000),
) -> dict[str, Any]:
    """Architecture 9: what good comment arcs share vs bad ones (read-only)."""

    from app.services.style_learner import analyze_style

    return analyze_style(db, limit=limit)


@router.post("/outcomes/style-proposal")
def outcomes_style_proposal(db: DbDep, user: UserDep) -> dict[str, Any]:
    """Emit a candidate style policy. Always shadow; never auto-activated."""

    from app.services.style_learner import propose_style_policy

    result = propose_style_policy(db)
    db.commit()
    return result


@router.post("/outcomes/sync")
def sync_outcomes(user: UserDep) -> dict[str, int]:
    """Run a read-only GitHub observation refresh for the current local user."""

    return sync_outcome_observer_sync(user_id=user.id)
