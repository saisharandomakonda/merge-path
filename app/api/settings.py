"""Settings + PAT save."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.api.auth import current_user
from app.config import settings as app_settings
from app.db.models import User
from app.db.session import get_db
from app.schemas.settings import PATSet, SettingsOut, SettingsUpdate
from app.services.codex_runner import CodexRunner
from app.services.github_client import GitHubClient, GitHubError
from app.services.mode import ALLOWED_MODES, DEFAULT_MODE, OPERATING_MODE_KEY
from app.services.runtime_settings import get_runtime_setting, set_runtime_setting
from app.utils.crypto import encrypt

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]
CurrentUser = Annotated[User, Depends(current_user)]


@router.get("/settings")
def get_settings(db: DbSession, user: CurrentUser) -> dict:
    codex_healthy = CodexRunner().health_check()
    return SettingsOut(
        github_pat_set=user.github_pat_encrypted is not None,
        github_writes_enabled=app_settings.github_writes_enabled,
        github_username=user.github_username,
        git_commit_email=user.git_commit_email,
        git_commit_name=user.git_commit_name,
        buffer_multiplier=get_runtime_setting(db, "buffer_multiplier", app_settings.buffer_multiplier),
        max_concurrent_runs=get_runtime_setting(db, "max_concurrent_runs", app_settings.max_concurrent_runs),
        min_health_score=get_runtime_setting(db, "min_health_score", app_settings.min_health_score),
        pause_all=get_runtime_setting(db, "pause_all", False),
        codex_binary=app_settings.codex_binary,
        codex_healthy=codex_healthy,
        operating_mode=get_runtime_setting(db, OPERATING_MODE_KEY, DEFAULT_MODE),
        auto_engage_after_onboarding=get_runtime_setting(
            db, "auto_engage_after_onboarding", app_settings.auto_engage_after_onboarding
        ),
        max_outstanding_comments_per_repo=get_runtime_setting(
            db, "max_outstanding_comments_per_repo", app_settings.max_outstanding_comments_per_repo
        ),
        max_outstanding_comments_global=get_runtime_setting(
            db, "max_outstanding_comments_global", app_settings.max_outstanding_comments_global
        ),
        comment_global_min_interval_minutes=get_runtime_setting(
            db, "comment_global_min_interval_minutes", app_settings.comment_global_min_interval_minutes
        ),
        outstanding_comment_window_hours=get_runtime_setting(
            db, "outstanding_comment_window_hours", app_settings.outstanding_comment_window_hours
        ),
    ).model_dump()


@router.put("/settings")
def update_settings(
    body: SettingsUpdate,
    db: DbSession,
    user: CurrentUser,
) -> dict:
    if body.git_commit_email is not None:
        user.git_commit_email = body.git_commit_email
    if body.git_commit_name is not None:
        user.git_commit_name = body.git_commit_name
    for k in ("buffer_multiplier", "max_concurrent_runs", "min_health_score", "pause_all"):
        v = getattr(body, k)
        if v is not None:
            set_runtime_setting(db, k, v)
    if body.operating_mode is not None:
        if body.operating_mode not in ALLOWED_MODES:
            raise HTTPException(
                status_code=422,
                detail={
                    "error": "invalid_mode",
                    "message": f"operating_mode must be one of {ALLOWED_MODES}",
                },
            )
        set_runtime_setting(db, OPERATING_MODE_KEY, body.operating_mode)
    for k in (
        "auto_engage_after_onboarding",
        "max_outstanding_comments_per_repo",
        "max_outstanding_comments_global",
        "comment_global_min_interval_minutes",
        "outstanding_comment_window_hours",
    ):
        v = getattr(body, k)
        if v is not None:
            set_runtime_setting(db, k, v)
    db.commit()
    return get_settings(db, user)


@router.put("/settings/pat")
def set_pat(body: PATSet, db: DbSession, user: CurrentUser) -> dict:
    pat = body.github_pat.strip()
    if not pat:
        raise HTTPException(status_code=400, detail={"error": "pat_invalid", "message": "empty PAT"})
    # Verify the PAT works
    try:
        gh = GitHubClient(pat=pat)
        me = gh.get_authenticated_user()
    except GitHubError as exc:
        raise HTTPException(status_code=400, detail={"error": "pat_invalid", "message": exc.message}) from None
    user.github_pat_encrypted = encrypt(pat)
    user.github_username = me.get("login")
    db.commit()
    return {"github_pat_set": True, "github_username": user.github_username}
