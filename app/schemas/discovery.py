"""Discovery schemas — filters + pool entries."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

ALLOWED_LANGUAGES = {"python", "javascript", "typescript", "go", "rust"}


class DiscoveryFilters(BaseModel):
    languages: list[str] = Field(default_factory=lambda: ["python"])
    min_stars: int = Field(default=100, ge=0)
    max_stars: int = Field(default=5000, ge=0)
    label: str | None = Field(default="good first issue")
    min_open_issues: int = Field(default=1, ge=0)  # drives `good-first-issues:>=N`
    min_total_open_issues: int = Field(
        default=300, ge=0,
        description="Repo must have at least this many TOTAL open issues "
                    "(maps to GitHub `open-issues:>=N`). Bigger pool → "
                    "higher chance of finding a reproducible bug. 0 disables.",
    )
    pushed_within_days: int = Field(default=30, ge=1, le=365)
    per_run_limit: int = Field(default=50, ge=1, le=100)
    active_cap: int = Field(default=50, ge=1, le=200)

    @field_validator("languages")
    @classmethod
    def _normalize_langs(cls, v: list[str]) -> list[str]:
        out: list[str] = []
        for item in v:
            key = item.strip().lower()
            if key in ALLOWED_LANGUAGES and key not in out:
                out.append(key)
        return out or ["python"]


class DiscoveryFiltersUpdate(BaseModel):
    languages: list[str] | None = None
    min_stars: int | None = Field(default=None, ge=0)
    max_stars: int | None = Field(default=None, ge=0)
    label: str | None = None
    min_open_issues: int | None = Field(default=None, ge=0)
    min_total_open_issues: int | None = Field(default=None, ge=0)
    pushed_within_days: int | None = Field(default=None, ge=1, le=365)
    per_run_limit: int | None = Field(default=None, ge=1, le=100)
    active_cap: int | None = Field(default=None, ge=1, le=200)


class DiscoveredRepoOut(BaseModel):
    id: int
    upstream_owner: str
    upstream_name: str
    upstream_url: str
    language: str | None = None
    stars: int | None = None
    description: str | None = None
    open_issues_count: int | None = None
    pushed_at: datetime | None = None
    status: str
    promoted_repo_id: int | None = None
    first_seen_at: datetime
    last_seen_at: datetime


class DiscoveryRefreshResponse(BaseModel):
    fetched: int
    new: int
    updated: int
    pool_total: int
    query: str
    # Search page this sweep walked; the cursor advances so the pool restocks.
    page: int = 1
