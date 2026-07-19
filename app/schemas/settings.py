"""Settings + activity schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class SettingsOut(BaseModel):
    github_pat_set: bool
    github_writes_enabled: bool
    github_username: str | None = None
    git_commit_email: str | None = None
    git_commit_name: str | None = None
    buffer_multiplier: float
    max_concurrent_runs: int
    min_health_score: int
    pause_all: bool
    codex_binary: str
    codex_healthy: bool
    operating_mode: str = "commenting"
    auto_engage_after_onboarding: bool
    max_outstanding_comments_per_repo: int
    max_outstanding_comments_global: int
    comment_global_min_interval_minutes: int
    outstanding_comment_window_hours: int


class SettingsUpdate(BaseModel):
    git_commit_email: str | None = None
    git_commit_name: str | None = None
    buffer_multiplier: float | None = None
    max_concurrent_runs: int | None = None
    min_health_score: int | None = None
    pause_all: bool | None = None
    operating_mode: str | None = None
    auto_engage_after_onboarding: bool | None = None
    max_outstanding_comments_per_repo: int | None = Field(default=None, ge=1, le=20)
    max_outstanding_comments_global: int | None = Field(default=None, ge=1, le=500)
    comment_global_min_interval_minutes: int | None = Field(default=None, ge=1, le=240)
    outstanding_comment_window_hours: int | None = Field(default=None, ge=1, le=168)


class PATSet(BaseModel):
    github_pat: str
